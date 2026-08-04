import unittest
from datetime import date, datetime, timedelta, timezone

import _bootstrap  # noqa: F401
from mes_mnq.backtest import Bar
from mes_mnq.derivations import (
    aggregate_daily_bars,
    aggregate_intraday_bars,
    align_common_sessions,
)


EASTERN = timezone(timedelta(hours=-4))


def session(symbol: str, day: date, count: int = 12) -> tuple[Bar, ...]:
    output = []
    for index in range(count):
        local = datetime(day.year, day.month, day.day, 9, 30, tzinfo=EASTERN) + timedelta(
            minutes=5 * index
        )
        price = 100 + index
        output.append(
            Bar.from_mapping(
                {
                    "symbol": symbol,
                    "local_symbol": f"{symbol}U6",
                    "con_id": 100,
                    "expiration": "2026-09-18",
                    "session_date": day.isoformat(),
                    "time_epoch": int(local.timestamp()),
                    "time_utc": local.astimezone(timezone.utc).isoformat(),
                    "time_et": local.isoformat(),
                    "open": price,
                    "high": price + 1,
                    "low": price - 1,
                    "close": price + 0.25,
                    "volume": 10,
                    "weighted_average_price": price,
                    "trade_count": 2,
                }
            )
        )
    return tuple(output)


class DerivationTests(unittest.TestCase):
    def test_five_minute_bars_aggregate_to_thirty_minutes(self) -> None:
        bars = session("MES", date(2026, 8, 3))
        output = aggregate_intraday_bars(
            bars,
            expected_source_bars=12,
            target_minutes=30,
        )
        self.assertEqual(len(output), 2)
        self.assertEqual(output[0].open, bars[0].open)
        self.assertEqual(output[0].close, bars[5].close)
        self.assertEqual(output[0].high, max(bar.high for bar in bars[:6]))
        self.assertEqual(output[0].volume, 60)

    def test_session_aggregates_to_one_daily_bar(self) -> None:
        bars = session("MES", date(2026, 8, 3))
        daily = aggregate_daily_bars(bars, expected_source_bars=12)
        self.assertEqual(len(daily), 1)
        self.assertEqual(daily[0].close, bars[-1].close)

    def test_portfolio_alignment_uses_intersection_without_mutating_inputs(self) -> None:
        first = date(2026, 8, 3)
        second = date(2026, 8, 4)
        mes = session("MES", first) + session("MES", second)
        mnq = session("MNQ", second)
        aligned = align_common_sessions({"MES": mes, "MNQ": mnq})
        self.assertEqual({bar.session_date for bar in aligned["MES"]}, {second})
        self.assertEqual(len(mes), 24)


if __name__ == "__main__":
    unittest.main()
