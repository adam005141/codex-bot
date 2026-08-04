import csv
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import _bootstrap  # noqa: F401
from mes_mnq.backtest import (
    BacktestConfig,
    Bar,
    EntryOrder,
    ExitOrder,
    OrderType,
    Side,
    load_derived_bars,
    run_backtest,
    validate_bars,
)


EASTERN = timezone(timedelta(hours=-4))


def make_bar(
    minute_offset: int,
    *,
    session: date = date(2026, 8, 3),
    local_symbol: str = "MESU6",
    open_price: str = "100",
    high: str = "101",
    low: str = "99",
    close: str = "100",
) -> Bar:
    local_time = datetime.combine(session, datetime.min.time(), EASTERN) + timedelta(
        hours=9, minutes=30 + minute_offset
    )
    utc_time = local_time.astimezone(timezone.utc)
    return Bar.from_mapping(
        {
            "symbol": "MES",
            "local_symbol": local_symbol,
            "con_id": 123,
            "expiration": "2026-09-18",
            "session_date": session.isoformat(),
            "time_epoch": int(utc_time.timestamp()),
            "time_utc": utc_time.isoformat(),
            "time_et": local_time.isoformat(),
            "open": open_price,
            "high": high,
            "low": low,
            "close": close,
            "volume": "10",
            "weighted_average_price": close,
            "trade_count": 5,
        }
    )


def config(*, bars_per_session: int = 4, flatten: bool = True) -> BacktestConfig:
    return BacktestConfig(
        starting_equity="1000",
        commission_per_contract_per_side="1.25",
        slippage_points="0.25",
        expected_bars_per_session=bars_per_session,
        flatten_at_session_end=flatten,
    )


class DataBoundaryTests(unittest.TestCase):
    def test_valid_contiguous_session_passes(self) -> None:
        bars = tuple(make_bar(offset) for offset in (0, 5, 10, 15))
        validate_bars(bars, expected_bars_per_session=4)

    def test_duplicate_or_missing_interval_is_rejected(self) -> None:
        bars = (make_bar(0), make_bar(5), make_bar(15), make_bar(20))
        with self.assertRaisesRegex(ValueError, "contiguous"):
            validate_bars(bars, expected_bars_per_session=4)

    def test_mixed_contract_inside_one_session_is_rejected(self) -> None:
        bars = (make_bar(0), make_bar(5, local_symbol="MESM6"))
        with self.assertRaisesRegex(ValueError, "crosses local futures contracts"):
            validate_bars(bars, expected_bars_per_session=2)

    def test_non_tick_ohlc_is_rejected(self) -> None:
        bars = (make_bar(0, open_price="100.10"),)
        with self.assertRaisesRegex(ValueError, "aligned"):
            validate_bars(bars, expected_bars_per_session=1)

    def test_loader_preserves_decimal_prices(self) -> None:
        bar = make_bar(0, open_price="100.25", high="101.25", low="99.75", close="100.50")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bars.csv"
            with path.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=[
                    "symbol",
                    "local_symbol",
                    "con_id",
                    "expiration",
                    "session_date",
                    "time_epoch",
                    "time_utc",
                    "time_et",
                    "open",
                    "high",
                    "low",
                    "close",
                    "volume",
                    "weighted_average_price",
                    "trade_count",
                ])
                writer.writeheader()
                writer.writerow(
                    {
                        "symbol": bar.symbol,
                        "local_symbol": bar.local_symbol,
                        "con_id": bar.con_id,
                        "expiration": bar.expiration,
                        "session_date": bar.session_date,
                        "time_epoch": bar.time_epoch,
                        "time_utc": bar.time_utc.isoformat(),
                        "time_et": bar.time_et.isoformat(),
                        "open": bar.open,
                        "high": bar.high,
                        "low": bar.low,
                        "close": bar.close,
                        "volume": bar.volume,
                        "weighted_average_price": bar.weighted_average_price,
                        "trade_count": bar.trade_count,
                    }
                )
            loaded = load_derived_bars(path, expected_bars_per_session=1)
        self.assertEqual(loaded[0].open, Decimal("100.25"))


class EngineTests(unittest.TestCase):
    def test_strategy_never_receives_future_bars(self) -> None:
        bars = tuple(make_bar(offset) for offset in (0, 5, 10, 15))
        observed: list[tuple[int, int]] = []

        def strategy(context):
            observed.append((len(context.bars), context.bar.time_epoch))
            return None

        run_backtest(bars, strategy, config())
        self.assertEqual([length for length, _ in observed], [1, 2, 3, 4])
        self.assertEqual([epoch for _, epoch in observed], [bar.time_epoch for bar in bars])

    def test_market_signals_fill_at_later_opens_with_costs(self) -> None:
        bars = (
            make_bar(0, open_price="100", high="101", low="99", close="100"),
            make_bar(5, open_price="101", high="102", low="100", close="101"),
            make_bar(10, open_price="103", high="104", low="102", close="103"),
            make_bar(15, open_price="103", high="104", low="102", close="103"),
        )

        def strategy(context):
            if len(context.bars) == 1:
                return EntryOrder(Side.LONG, tag="market-round-trip")
            if len(context.bars) == 2 and context.position is not None:
                return ExitOrder("planned_exit")
            return None

        result = run_backtest(bars, strategy, config())
        trade = result.trades[0]
        self.assertEqual(trade.entry_price, Decimal("101.25"))
        self.assertEqual(trade.exit_price, Decimal("102.75"))
        self.assertEqual(trade.gross_pnl, Decimal("7.50"))
        self.assertEqual(trade.commission, Decimal("2.50"))
        self.assertEqual(trade.net_pnl, Decimal("5.00"))
        self.assertEqual(trade.exit_reason, "planned_exit")
        self.assertEqual(result.metrics.ending_equity, Decimal("1005.00"))
        self.assertEqual(result.metrics.gross_profit, Decimal("5.00"))

    def test_same_bar_stop_and_target_uses_conservative_stop(self) -> None:
        bars = (
            make_bar(0),
            make_bar(5, open_price="100", high="104", low="98", close="101"),
            make_bar(10),
            make_bar(15),
        )

        def strategy(context):
            if len(context.bars) == 1:
                return EntryOrder(
                    Side.LONG,
                    stop_loss="99",
                    take_profit="103",
                    tag="bracket",
                )
            return None

        result = run_backtest(bars, strategy, config())
        trade = result.trades[0]
        self.assertEqual(trade.exit_reason, "stop_loss")
        self.assertEqual(trade.entry_price, Decimal("100.25"))
        self.assertEqual(trade.exit_price, Decimal("98.75"))

    def test_relative_bracket_is_resolved_from_actual_fill(self) -> None:
        bars = (
            make_bar(0),
            make_bar(5, open_price="102", high="103", low="100", close="101"),
            make_bar(10),
            make_bar(15),
        )

        def strategy(context):
            if len(context.bars) == 1:
                return EntryOrder(Side.LONG, stop_distance="1.25")
            return None

        result = run_backtest(bars, strategy, config())
        trade = result.trades[0]
        self.assertEqual(trade.entry_price, Decimal("102.25"))
        self.assertEqual(trade.exit_price, Decimal("100.75"))
        self.assertEqual(trade.exit_reason, "stop_loss")

    def test_absolute_and_relative_brackets_are_mutually_exclusive(self) -> None:
        with self.assertRaisesRegex(ValueError, "not both"):
            EntryOrder(Side.LONG, stop_loss="99", stop_distance="1")

    def test_short_stop_entry_is_gap_aware_and_target_can_fill_same_bar(self) -> None:
        bars = (
            make_bar(0),
            make_bar(5, open_price="98", high="100", low="94", close="96"),
            make_bar(10),
            make_bar(15),
        )

        def strategy(context):
            if len(context.bars) == 1:
                return EntryOrder(
                    Side.SHORT,
                    order_type=OrderType.STOP,
                    trigger_price="99",
                    stop_loss="102",
                    take_profit="95",
                )
            return None

        result = run_backtest(bars, strategy, config())
        trade = result.trades[0]
        self.assertEqual(trade.entry_price, Decimal("97.75"))
        self.assertEqual(trade.exit_price, Decimal("95"))
        self.assertEqual(trade.exit_reason, "take_profit")

    def test_unfilled_entry_expires_without_a_trade(self) -> None:
        bars = (
            make_bar(0),
            make_bar(5, low="96"),
            make_bar(10, low="96"),
            make_bar(15, low="96"),
        )

        def strategy(context):
            if len(context.bars) == 1:
                return EntryOrder(
                    Side.LONG,
                    order_type=OrderType.LIMIT,
                    trigger_price="95",
                    expires_after_bars=2,
                )
            return None

        result = run_backtest(bars, strategy, config())
        self.assertEqual(result.trades, ())
        self.assertEqual(result.canceled_entry_count, 1)

    def test_session_boundary_forces_flat(self) -> None:
        next_session = date(2026, 8, 4)
        bars = (
            make_bar(0),
            make_bar(5, high="102", close="102"),
            make_bar(0, session=next_session),
            make_bar(5, session=next_session),
        )

        def strategy(context):
            if len(context.bars) == 1:
                return EntryOrder(Side.LONG)
            return None

        result = run_backtest(bars, strategy, config(bars_per_session=2))
        self.assertEqual(result.trades[0].exit_reason, "session_end")
        self.assertEqual(result.trades[0].exit_time, bars[1].time_et)

    def test_daily_close_signal_can_enter_next_session_when_enabled(self) -> None:
        sessions = (date(2026, 8, 3), date(2026, 8, 4), date(2026, 8, 5))
        bars = tuple(make_bar(0, session=session) for session in sessions)

        def strategy(context):
            if len(context.bars) in (1, 2):
                return EntryOrder(Side.LONG, stop_distance="2")
            return None

        settings = BacktestConfig(
            commission_per_contract_per_side="1.25",
            slippage_points="0.25",
            expected_bars_per_session=1,
            expected_bar_minutes=390,
            flatten_at_session_end=True,
            allow_session_boundary_entries=True,
        )
        result = run_backtest(bars, strategy, settings)
        self.assertEqual(len(result.trades), 2)
        self.assertEqual(result.trades[0].entry_time, bars[1].time_et)
        self.assertEqual(result.trades[0].exit_reason, "session_end")
        self.assertEqual(result.trades[1].entry_time, bars[2].time_et)

    def test_boundary_entry_never_crosses_a_contract_roll(self) -> None:
        bars = (
            make_bar(0, local_symbol="MESM6"),
            make_bar(0, session=date(2026, 8, 4), local_symbol="MESU6"),
        )
        settings = BacktestConfig(
            expected_bars_per_session=1,
            expected_bar_minutes=390,
            allow_session_boundary_entries=True,
        )

        with self.assertRaisesRegex(ValueError, "no eligible later bar"):
            run_backtest(bars, lambda context: EntryOrder(Side.LONG), settings)

    def test_contract_roll_forces_flat_even_when_overnight_is_allowed(self) -> None:
        next_session = date(2026, 8, 4)
        bars = (
            make_bar(0, local_symbol="MESM6"),
            make_bar(5, local_symbol="MESM6", high="102", close="102"),
            make_bar(0, session=next_session, local_symbol="MESU6"),
            make_bar(5, session=next_session, local_symbol="MESU6"),
        )

        def strategy(context):
            if len(context.bars) == 1:
                return EntryOrder(Side.LONG)
            return None

        result = run_backtest(
            bars,
            strategy,
            config(bars_per_session=2, flatten=False),
        )
        self.assertEqual(result.trades[0].exit_reason, "contract_roll")

    def test_order_on_final_bar_is_rejected_instead_of_silently_dropped(self) -> None:
        bars = tuple(make_bar(offset) for offset in (0, 5, 10, 15))

        def strategy(context):
            return EntryOrder(Side.LONG) if context.is_data_end else None

        with self.assertRaisesRegex(ValueError, "no eligible later bar"):
            run_backtest(bars, strategy, config())

    def test_slippage_must_be_tick_aligned(self) -> None:
        bars = tuple(make_bar(offset) for offset in (0, 5, 10, 15))
        settings = BacktestConfig(
            slippage_points="0.10",
            expected_bars_per_session=4,
        )
        with self.assertRaisesRegex(ValueError, "align"):
            run_backtest(bars, lambda context: None, settings)


if __name__ == "__main__":
    unittest.main()
