import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import _bootstrap  # noqa: F401
from mes_mnq.ibkr_historical_smoke import (
    EXPECTED_RTH_5_MINUTE_BARS,
    SYMBOLS,
    bar_to_dict,
    qualification,
    summarize_bars,
    validate_bar,
    write_result,
)


def make_bars(day: int = 1, count: int = EXPECTED_RTH_5_MINUTE_BARS) -> list[dict]:
    start = datetime(2026, 8, day, 13, 30, tzinfo=timezone.utc)
    bars = []
    for offset in range(count):
        timestamp = start + timedelta(minutes=5 * offset)
        bars.append(
            {
                "time_epoch": int(timestamp.timestamp()),
                "time_utc": timestamp.isoformat(),
                "open": 6400.0,
                "high": 6401.0,
                "low": 6399.0,
                "close": 6400.5,
                "volume": 10.0,
                "weighted_average_price": 6400.25,
                "trade_count": 5,
            }
        )
    return bars


def successful_result() -> dict:
    bars = {symbol: make_bars() for symbol in SYMBOLS}
    return {
        "handshake": {"completed": True},
        "bars": bars,
        "validation": {symbol: summarize_bars(values) for symbol, values in bars.items()},
        "errors": [{"code": 2106, "message": "HMDS data farm connection is OK"}],
    }


class HistoricalSmokeTests(unittest.TestCase):
    def test_ibkr_bar_average_field_is_serialized(self) -> None:
        timestamp = int(datetime(2026, 8, 1, tzinfo=timezone.utc).timestamp())
        bar = SimpleNamespace(
            date=str(timestamp),
            open=6400,
            high=6401,
            low=6399,
            close=6400.5,
            volume=10,
            average=6400.25,
            barCount=5,
        )
        serialized = bar_to_dict(bar)
        self.assertEqual(serialized["weighted_average_price"], 6400.25)

    def test_complete_matching_sessions_qualify(self) -> None:
        qualified, reasons = qualification(successful_result())
        self.assertTrue(qualified)
        self.assertEqual(reasons, [])

    def test_missing_symbol_fails(self) -> None:
        result = successful_result()
        result["bars"]["MNQ"] = []
        qualified, reasons = qualification(result)
        self.assertFalse(qualified)
        self.assertIn("no historical bars returned for MNQ", reasons)

    def test_incomplete_session_fails(self) -> None:
        result = successful_result()
        result["bars"]["MES"] = make_bars(count=89)
        result["validation"]["MES"] = summarize_bars(result["bars"]["MES"])
        qualified, reasons = qualification(result)
        self.assertFalse(qualified)
        self.assertIn("no complete 90-bar IBKR RTH session returned for MES", reasons)

    def test_mismatched_session_dates_fail(self) -> None:
        result = successful_result()
        result["bars"]["MNQ"] = make_bars(day=2)
        result["validation"]["MNQ"] = summarize_bars(result["bars"]["MNQ"])
        qualified, reasons = qualification(result)
        self.assertFalse(qualified)
        self.assertIn(
            "MES and MNQ did not return the same latest complete RTH session", reasons
        )

    def test_invalid_ohlc_is_detected(self) -> None:
        bar = make_bars(count=1)[0]
        bar["high"] = bar["low"] - 1
        self.assertIn("high is below another OHLC value", validate_bar(bar))

    def test_non_informational_error_fails(self) -> None:
        result = successful_result()
        result["errors"].append({"code": 162, "message": "historical data error"})
        qualified, reasons = qualification(result)
        self.assertFalse(qualified)
        self.assertIn("one or more non-informational API errors occurred", reasons)

    def test_raw_result_cannot_be_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "raw.json"
            write_result(path, {"qualified": True})
            with self.assertRaises(FileExistsError):
                write_result(path, {"qualified": False})


if __name__ == "__main__":
    unittest.main()
