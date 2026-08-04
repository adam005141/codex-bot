import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import _bootstrap  # noqa: F401
from mes_mnq.backtest import Bar
from mes_mnq.commodity_orb import CommodityOrbConfig, run_commodity_orb
from mes_mnq.contracts import get_contract
from mes_mnq.grinder import GrinderConfig, cutler_rsi, plan_grinder_entry, run_grinder, simple_atr
from mes_mnq.portfolio_research import load_independent_five_minute
from mes_mnq.validation import evaluate_edge_gate


EASTERN = timezone(timedelta(hours=-4))


def make_bar(
    symbol: str,
    session: date,
    minute_offset: int,
    *,
    open_price: str,
    high: str,
    low: str,
    close: str,
) -> Bar:
    local_time = datetime.combine(session, datetime.min.time(), EASTERN) + timedelta(
        hours=9, minutes=30 + minute_offset
    )
    utc_time = local_time.astimezone(timezone.utc)
    return Bar.from_mapping(
        {
            "symbol": symbol,
            "local_symbol": f"{symbol}Z6",
            "con_id": 123,
            "expiration": "2026-12-28",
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


class GrinderTests(unittest.TestCase):
    def test_portfolio_loader_preserves_each_symbols_full_history(self) -> None:
        observed = {
            "MES-5min-cash_index.csv": ("mes-1", "mes-2"),
            "MGC-5min-cash_index.csv": ("mgc-1",),
        }

        def fake_load(path):
            return observed[Path(path).name]

        with patch("mes_mnq.portfolio_research.load_derived_bars", side_effect=fake_load):
            loaded = load_independent_five_minute("run", ("MES", "MGC"))
        self.assertEqual(loaded["MES"], ("mes-1", "mes-2"))
        self.assertEqual(loaded["MGC"], ("mgc-1",))

    def test_cutler_rsi_and_atr_are_close_only_and_wilder_free(self) -> None:
        closes = [Decimal(value) for value in ("10", "11", "10", "9")]
        self.assertEqual(cutler_rsi(closes, 2), Decimal("0"))
        bars = tuple(
            make_bar(
                "MES",
                date(2026, 1, 1) + timedelta(days=index),
                0,
                open_price=str(close),
                high=str(close + 1),
                low=str(close - 1),
                close=str(close),
            )
            for index, close in enumerate(closes)
        )
        self.assertEqual(simple_atr(bars, 2), Decimal("2"))

    def test_budget_capped_stop_and_wide_setup_guard(self) -> None:
        contract = get_contract("MES")
        plan = plan_grinder_entry(contract, Decimal("10"), GrinderConfig())
        self.assertEqual(plan, (Decimal("30"), 1))
        self.assertIsNone(plan_grinder_entry(contract, Decimal("101"), GrinderConfig()))

    def test_daily_signal_enters_next_open_and_flattens_same_session(self) -> None:
        prices = [Decimal("100")] * 199 + [Decimal("120"), Decimal("119"), Decimal("118"), Decimal("118")]
        bars = tuple(
            make_bar(
                "MES",
                date(2025, 1, 1) + timedelta(days=index),
                0,
                open_price=str(close),
                high=str(close + 1),
                low=str(close - 1),
                close=str(close),
            )
            for index, close in enumerate(prices)
        )
        result = run_grinder(bars, GrinderConfig(skip_friday_entries=False))
        self.assertEqual(len(result.trades), 1)
        trade = result.trades[0]
        self.assertEqual(trade.entry_time, bars[-1].time_et)
        self.assertEqual(trade.exit_time, bars[-1].time_et)
        self.assertEqual(trade.exit_reason, "data_end")


class CommodityOrbTests(unittest.TestCase):
    def test_long_breakout_uses_two_bar_range_and_rides_to_close(self) -> None:
        session = date(2026, 8, 3)
        bars = []
        for index in range(13):
            if index < 2:
                values = ("100", "101", "99", "100")
            elif index == 2:
                values = ("100", "102", "100", "101.5")
            else:
                values = ("101.5", "102", "101", "101.5")
            bars.append(
                make_bar(
                    "MGC",
                    session,
                    index * 30,
                    open_price=values[0],
                    high=values[1],
                    low=values[2],
                    close=values[3],
                )
            )
        result = run_commodity_orb(tuple(bars))
        self.assertEqual(len(result.trades), 1)
        trade = result.trades[0]
        self.assertEqual(trade.entry_price, Decimal("101.2"))
        self.assertEqual(trade.exit_reason, "data_end")
        self.assertEqual(trade.exit_price, Decimal("101.4"))

    def test_wide_opening_range_is_skipped(self) -> None:
        session = date(2026, 8, 3)
        bars = tuple(
            make_bar(
                "MGC",
                session,
                index * 30,
                open_price="100",
                high="130" if index < 2 else "131",
                low="70" if index < 2 else "100",
                close="100",
            )
            for index in range(13)
        )
        result = run_commodity_orb(bars, CommodityOrbConfig())
        self.assertEqual(result.trades, ())


class EdgeGateTests(unittest.TestCase):
    def test_empty_sample_cannot_pass(self) -> None:
        gate = evaluate_edge_gate(())
        self.assertFalse(gate.passed)
        self.assertFalse(gate.minimum_sample_pass)
        self.assertIsNone(gate.blow_rate_pass)


if __name__ == "__main__":
    unittest.main()
