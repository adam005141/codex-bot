import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import _bootstrap  # noqa: F401
from mes_mnq.ibkr_historical_collector import (
    HISTORICAL_REQUEST_DURATION,
    SESSION_POLICIES,
    acceptable_empty_history,
    build_roll_schedule,
    create_run_directory,
    derive_continuous_bars,
    eligible_contracts,
    history_request_succeeded,
    parse_expiration,
    retryable_history_failure,
    weekly_chunks,
)


def contract(local_symbol: str, expiration: str, con_id: int = 1) -> dict:
    return {
        "con_id": con_id,
        "symbol": "MES",
        "local_symbol": local_symbol,
        "security_type": "FUT",
        "expiration": expiration,
        "currency": "USD",
        "multiplier": "5",
    }


def raw_payload(local_symbol: str, session: date, count: int = 90) -> dict:
    start = datetime.combine(session, datetime.min.time(), timezone.utc) + timedelta(hours=13, minutes=30)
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
    return {
        "contract": {
            "con_id": 1,
            "local_symbol": local_symbol,
            "expiration": "2026-09-18",
        },
        "bars": bars,
    }


class HistoricalCollectorTests(unittest.TestCase):
    def test_completed_no_data_week_is_accepted_but_entitlement_error_is_not(self) -> None:
        empty = {
            "completed": True,
            "bars": [],
            "errors": [
                {
                    "code": 162,
                    "message": "Historical Market Data Service error message:HMDS query returned no data: MESZ5@CME Trades",
                }
            ],
        }
        self.assertTrue(acceptable_empty_history(empty))
        self.assertTrue(history_request_succeeded(empty))
        entitlement = {
            **empty,
            "errors": empty["errors"]
            + [{"code": 354, "message": "Not subscribed to requested market data"}],
        }
        self.assertFalse(acceptable_empty_history(entitlement))
        self.assertFalse(history_request_succeeded(entitlement))

    def test_empty_response_requires_completed_request_and_explicit_no_data_error(self) -> None:
        self.assertFalse(
            acceptable_empty_history({"completed": False, "bars": [], "errors": []})
        )
        self.assertFalse(
            acceptable_empty_history({"completed": True, "bars": [], "errors": []})
        )
        self.assertFalse(
            acceptable_empty_history(
                {
                    "completed": True,
                    "bars": [{"close": 1}],
                    "errors": [{"code": 162, "message": "HMDS query returned no data"}],
                }
            )
        )

    def test_expiration_parsing_accepts_ibkr_date(self) -> None:
        self.assertEqual(parse_expiration("20260918"), date(2026, 9, 18))
        self.assertEqual(parse_expiration("2026-09-18"), date(2026, 9, 18))

    def test_eligible_contracts_reject_wrong_multiplier_and_non_quarterly_months(self) -> None:
        records = [
            contract("MESU6", "2026-09-18", 1),
            {**contract("MESQ6", "2026-08-21", 2)},
            {**contract("ESU6", "2026-09-18", 3), "multiplier": "50"},
        ]
        self.assertEqual([item["local_symbol"] for item in eligible_contracts(records, "MES")], ["MESU6"])

    def test_price_proxy_contracts_keep_micro_research_symbol(self) -> None:
        records = [
            {
                **contract("NGU6", "2026-09-25", 10),
                "symbol": "NG",
                "multiplier": "10000",
            },
            {
                **contract("MNGU6", "2026-09-25", 11),
                "symbol": "MNG",
                "multiplier": "1000",
            },
        ]
        eligible = eligible_contracts(records, "MNG")
        self.assertEqual([item["local_symbol"] for item in eligible], ["NGU6"])
        schedule = build_roll_schedule(
            eligible, "MNG", date(2026, 9, 1), date(2026, 9, 10), roll_days=8
        )
        self.assertEqual(schedule[0]["symbol"], "MNG")
        self.assertEqual(schedule[0]["price_symbol"], "NG")

    def test_roll_schedule_switches_eight_days_before_expiration(self) -> None:
        records = [
            contract("MESM6", "2026-06-19", 1),
            contract("MESU6", "2026-09-18", 2),
        ]
        schedule = build_roll_schedule(
            records, "MES", date(2026, 6, 1), date(2026, 6, 30), roll_days=8
        )
        self.assertEqual(schedule[0]["local_symbol"], "MESM6")
        self.assertEqual(schedule[0]["window_end"], "2026-06-10")
        self.assertEqual(schedule[1]["local_symbol"], "MESU6")
        self.assertEqual(schedule[1]["window_start"], "2026-06-11")

    def test_weekly_chunks_cover_range_without_gaps(self) -> None:
        chunks = weekly_chunks(date(2026, 7, 1), date(2026, 7, 20))
        self.assertEqual([chunk.calendar_days for chunk in chunks], [7, 7, 6])
        self.assertEqual(chunks[0].start, date(2026, 7, 1))
        self.assertEqual(chunks[-1].end, date(2026, 7, 20))
        self.assertEqual(HISTORICAL_REQUEST_DURATION, "1 W")

    def test_cash_session_derivation_filters_ibkr_post_cash_bars(self) -> None:
        session = date(2026, 8, 3)
        schedule = [
            {
                "local_symbol": "MESU6",
                "window_start": session.isoformat(),
                "window_end": session.isoformat(),
            }
        ]
        bars, summary = derive_continuous_bars(
            "MES", [raw_payload("MESU6", session)], schedule, SESSION_POLICIES["cash_index"]
        )
        self.assertEqual(len(bars), 78)
        self.assertEqual(summary["complete_sessions"], ["2026-08-03"])
        self.assertTrue(bars[-1]["time_et"].startswith("2026-08-03T15:55:00"))

    def test_incomplete_cash_session_is_retained_only_in_summary(self) -> None:
        session = date(2026, 8, 3)
        schedule = [
            {
                "local_symbol": "MESU6",
                "window_start": session.isoformat(),
                "window_end": session.isoformat(),
            }
        ]
        bars, summary = derive_continuous_bars(
            "MES", [raw_payload("MESU6", session, count=77)], schedule, SESSION_POLICIES["cash_index"]
        )
        self.assertEqual(bars, [])
        self.assertEqual(summary["dropped_incomplete_sessions"], {"2026-08-03": 77})

    def test_run_directory_is_never_reused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            created = create_run_directory(root, "fixed-run")
            self.assertTrue(created.is_dir())
            with self.assertRaises(FileExistsError):
                create_run_directory(root, "fixed-run")

    def test_timeout_and_pacing_failures_are_retryable(self) -> None:
        self.assertTrue(retryable_history_failure({"errors": [{"code": -5}]}))
        self.assertTrue(
            retryable_history_failure(
                {"errors": [{"code": 162, "message": "Historical data pacing violation"}]}
            )
        )
        self.assertFalse(
            retryable_history_failure(
                {"errors": [{"code": 200, "message": "No security definition"}]}
            )
        )


if __name__ == "__main__":
    unittest.main()
