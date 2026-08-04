"""Read-only, immutable IBKR five-minute futures history collector."""

from __future__ import annotations

import argparse
import csv
import json
import threading
import time
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time as wall_time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Sequence
from zoneinfo import ZoneInfo

from .contracts import get_contract
from .instruments import (
    DEFAULT_SYMBOLS,
    HistoricalInstrument,
    instrument_for,
    normalize_symbols,
)
from .ibkr_api_inventory import (
    INFORMATIONAL_ERROR_CODES,
    sanitize_text,
    utc_now,
)
from .ibkr_historical_smoke import bar_to_dict, validate_bar


SYMBOLS = DEFAULT_SYMBOLS
NEW_YORK = ZoneInfo("America/New_York")
MAX_CALENDAR_DAYS = 730
HISTORICAL_REQUEST_DURATION = "1 W"

try:
    from ibapi.client import EClient
    from ibapi.contract import Contract
    from ibapi.wrapper import EWrapper

    _IBAPI_IMPORT_ERROR: Exception | None = None
except Exception as exc:  # pragma: no cover - exercised without the optional API
    EClient = None  # type: ignore[assignment]
    EWrapper = object  # type: ignore[assignment,misc]
    Contract = None  # type: ignore[assignment]
    _IBAPI_IMPORT_ERROR = exc


@dataclass(frozen=True)
class SessionPolicy:
    name: str
    start: wall_time
    end: wall_time
    expected_five_minute_bars: int


SESSION_POLICIES = {
    "cash_index": SessionPolicy(
        name="cash_index",
        start=wall_time(9, 30),
        end=wall_time(16, 0),
        expected_five_minute_bars=78,
    ),
    "ibkr_rth": SessionPolicy(
        name="ibkr_rth",
        start=wall_time(9, 30),
        end=wall_time(17, 0),
        expected_five_minute_bars=90,
    ),
}


@dataclass(frozen=True)
class DateChunk:
    start: date
    end: date

    @property
    def calendar_days(self) -> int:
        return (self.end - self.start).days + 1


def parse_expiration(value: Any) -> date:
    text = str(value or "").strip()
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return date.fromisoformat(text[:10])
    if len(text) < 8 or not text[:8].isdigit():
        raise ValueError(f"invalid futures expiration: {text!r}")
    return datetime.strptime(text[:8], "%Y%m%d").date()


def contract_record(details: Any) -> dict[str, Any]:
    contract = details.contract
    expiration_text = (
        getattr(details, "realExpirationDate", "")
        or getattr(contract, "lastTradeDateOrContractMonth", "")
    )
    expiration = parse_expiration(expiration_text)
    return {
        "con_id": int(getattr(contract, "conId", 0)),
        "symbol": str(getattr(contract, "symbol", "")),
        "local_symbol": str(getattr(contract, "localSymbol", "")),
        "security_type": str(getattr(contract, "secType", "")),
        "expiration": expiration.isoformat(),
        "expiration_ibkr": str(expiration_text),
        "exchange": str(getattr(contract, "exchange", "")),
        "currency": str(getattr(contract, "currency", "")),
        "multiplier": str(getattr(contract, "multiplier", "")),
        "trading_class": str(getattr(contract, "tradingClass", "")),
        "minimum_tick": float(getattr(details, "minTick", 0.0)),
        "time_zone": str(getattr(details, "timeZoneId", "")),
        "trading_hours": str(getattr(details, "tradingHours", "")),
        "liquid_hours": str(getattr(details, "liquidHours", "")),
    }


def eligible_contracts(records: list[dict[str, Any]], symbol: str) -> list[dict[str, Any]]:
    instrument = instrument_for(symbol)
    eligible: dict[date, dict[str, Any]] = {}
    for record in records:
        try:
            expiration = parse_expiration(record.get("expiration"))
            multiplier = Decimal(str(record.get("multiplier")))
        except (ValueError, InvalidOperation):
            continue
        if (
            record.get("symbol") != instrument.ibkr_symbol
            or record.get("security_type") != "FUT"
            or record.get("currency") != "USD"
            or expiration.month not in instrument.contract_months
            or multiplier != instrument.data_multiplier
        ):
            continue
        if expiration in eligible:
            raise ValueError(f"ambiguous {symbol} contracts for expiration {expiration}")
        eligible[expiration] = record
    return [eligible[key] for key in sorted(eligible)]


def build_roll_schedule(
    records: list[dict[str, Any]],
    symbol: str,
    start_date: date,
    end_date: date,
    roll_days: int = 8,
) -> list[dict[str, Any]]:
    if start_date > end_date:
        raise ValueError("start_date must be on or before end_date")
    if not 0 <= roll_days <= 30:
        raise ValueError("roll_days must be between 0 and 30")

    contracts = eligible_contracts(records, symbol)
    cursor = start_date
    index = 0
    while index < len(contracts):
        expiration = parse_expiration(contracts[index]["expiration"])
        if cursor < expiration - timedelta(days=roll_days):
            break
        index += 1

    schedule: list[dict[str, Any]] = []
    while cursor <= end_date:
        if index >= len(contracts):
            raise ValueError(
                f"contract discovery did not return a {symbol} contract covering {cursor}"
            )
        record = contracts[index]
        expiration = parse_expiration(record["expiration"])
        roll_date = expiration - timedelta(days=roll_days)
        window_end = min(end_date, roll_date - timedelta(days=1))
        if window_end < cursor:
            index += 1
            continue
        schedule.append(
            {
                "symbol": symbol,
                "price_symbol": instrument_for(symbol).ibkr_symbol,
                "local_symbol": record["local_symbol"],
                "con_id": record["con_id"],
                "expiration": expiration.isoformat(),
                "roll_date": roll_date.isoformat(),
                "window_start": cursor.isoformat(),
                "window_end": window_end.isoformat(),
                "contract": record,
            }
        )
        cursor = window_end + timedelta(days=1)
        index += 1
    return schedule


def weekly_chunks(start_date: date, end_date: date) -> list[DateChunk]:
    if start_date > end_date:
        raise ValueError("start_date must be on or before end_date")
    chunks: list[DateChunk] = []
    cursor = start_date
    while cursor <= end_date:
        chunk_end = min(cursor + timedelta(days=6), end_date)
        chunks.append(DateChunk(cursor, chunk_end))
        cursor = chunk_end + timedelta(days=1)
    return chunks


def _window_for_session(
    schedule: list[dict[str, Any]], session_date: date
) -> dict[str, Any] | None:
    for window in schedule:
        if date.fromisoformat(window["window_start"]) <= session_date <= date.fromisoformat(
            window["window_end"]
        ):
            return window
    return None


def derive_continuous_bars(
    symbol: str,
    raw_payloads: list[dict[str, Any]],
    schedule: list[dict[str, Any]],
    policy: SessionPolicy,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    selected_by_epoch: dict[int, dict[str, Any]] = {}
    invalid_bars: list[dict[str, Any]] = []
    duplicate_count = 0
    conflicts: list[dict[str, Any]] = []

    for payload in raw_payloads:
        contract = payload["contract"]
        for bar in payload.get("bars", []):
            epoch = int(bar["time_epoch"])
            local_dt = datetime.fromtimestamp(epoch, timezone.utc).astimezone(NEW_YORK)
            session_date = local_dt.date()
            window = _window_for_session(schedule, session_date)
            if not window or contract["local_symbol"] != window["local_symbol"]:
                continue
            if not policy.start <= local_dt.time().replace(tzinfo=None) < policy.end:
                continue

            problems = validate_bar(bar)
            if problems:
                invalid_bars.append(
                    {"local_symbol": contract["local_symbol"], "time_epoch": epoch, "reasons": problems}
                )
                continue
            derived = {
                "symbol": symbol,
                "local_symbol": contract["local_symbol"],
                "con_id": contract["con_id"],
                "expiration": contract["expiration"],
                "session_date": session_date.isoformat(),
                "time_epoch": epoch,
                "time_utc": bar["time_utc"],
                "time_et": local_dt.isoformat(),
                "open": bar["open"],
                "high": bar["high"],
                "low": bar["low"],
                "close": bar["close"],
                "volume": bar["volume"],
                "weighted_average_price": bar["weighted_average_price"],
                "trade_count": bar["trade_count"],
            }
            previous = selected_by_epoch.get(epoch)
            if previous is not None:
                duplicate_count += 1
                comparable = ("open", "high", "low", "close", "volume", "local_symbol")
                if any(previous[field] != derived[field] for field in comparable):
                    conflicts.append(
                        {
                            "time_epoch": epoch,
                            "first_local_symbol": previous["local_symbol"],
                            "second_local_symbol": derived["local_symbol"],
                        }
                    )
                continue
            selected_by_epoch[epoch] = derived

    selected = [selected_by_epoch[key] for key in sorted(selected_by_epoch)]
    counts = Counter(bar["session_date"] for bar in selected)
    complete_sessions = sorted(
        session
        for session, count in counts.items()
        if count == policy.expected_five_minute_bars
    )
    complete_set = set(complete_sessions)
    output = [bar for bar in selected if bar["session_date"] in complete_set]
    dropped = {
        session: count
        for session, count in sorted(counts.items())
        if session not in complete_set
    }
    summary = {
        "symbol": symbol,
        "session_policy": policy.name,
        "expected_bars_per_complete_session": policy.expected_five_minute_bars,
        "selected_bar_count_before_completeness_filter": len(selected),
        "output_bar_count": len(output),
        "complete_sessions": complete_sessions,
        "session_bar_counts_before_filter": dict(sorted(counts.items())),
        "dropped_incomplete_sessions": dropped,
        "duplicate_bar_count": duplicate_count,
        "conflicts": conflicts,
        "invalid_bars": invalid_bars,
        "timestamps_strictly_increasing": all(
            left["time_epoch"] < right["time_epoch"] for left, right in zip(output, output[1:])
        ),
    }
    return output, summary


def write_json_exclusive(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write("\n")


CSV_FIELDS = (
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
)


def write_csv_exclusive(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def create_run_directory(root: Path, run_id: str | None = None) -> Path:
    identifier = run_id or (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ") + f"-{uuid.uuid4().hex[:8]}"
    )
    run_directory = root / "runs" / identifier
    run_directory.mkdir(parents=True, exist_ok=False)
    return run_directory


if EClient is not None:

    class HistoricalCollectorApp(EWrapper, EClient):  # type: ignore[misc]
        """IB API client limited to contract details and historical bars."""

        def __init__(self) -> None:
            EWrapper.__init__(self)
            EClient.__init__(self, self)
            self.handshake_event = threading.Event()
            self.contract_events: dict[int, threading.Event] = {}
            self.contract_records: dict[int, list[dict[str, Any]]] = {}
            self.history_events: dict[int, threading.Event] = {}
            self.history_bars: dict[int, list[dict[str, Any]]] = {}
            self.history_ranges: dict[int, dict[str, str]] = {}
            self.errors: list[dict[str, Any]] = []
            self.handshake: dict[str, Any] = {"completed": False}
            self.broker_time_epoch: int | None = None

        def nextValidId(self, orderId: int) -> None:  # noqa: N802
            self.handshake = {
                "completed": True,
                "completed_at": utc_now(),
                "server_version": self.serverVersion(),
                "connection_time": sanitize_text(self.twsConnectionTime()),
            }
            self.handshake_event.set()

        def managedAccounts(self, accountsList: str) -> None:  # noqa: N802
            return None

        def currentTime(self, broker_time: int) -> None:  # noqa: N802
            self.broker_time_epoch = broker_time

        def contractDetails(self, reqId: int, details: Any) -> None:  # noqa: N802
            if reqId in self.contract_records:
                try:
                    self.contract_records[reqId].append(contract_record(details))
                except Exception as exc:
                    self.errors.append(
                        {
                            "request_id": reqId,
                            "code": -3,
                            "message": sanitize_text(exc),
                            "observed_at": utc_now(),
                        }
                    )

        def contractDetailsEnd(self, reqId: int) -> None:  # noqa: N802
            event = self.contract_events.get(reqId)
            if event:
                event.set()

        def historicalData(self, reqId: int, bar: Any) -> None:  # noqa: N802
            if reqId in self.history_bars:
                self.history_bars[reqId].append(bar_to_dict(bar))

        def historicalDataEnd(self, reqId: int, start: str, end: str) -> None:  # noqa: N802
            self.history_ranges[reqId] = {
                "response_start": sanitize_text(start),
                "response_end": sanitize_text(end),
            }
            event = self.history_events.get(reqId)
            if event:
                event.set()

        def error(  # noqa: N802
            self,
            reqId: int,
            errorCode: int,
            errorString: str,
            advancedOrderRejectJson: str = "",
        ) -> None:
            error = {
                "request_id": reqId,
                "code": errorCode,
                "message": sanitize_text(errorString),
                "observed_at": utc_now(),
            }
            if advancedOrderRejectJson:
                error["advanced_reject"] = sanitize_text(advancedOrderRejectJson)
            self.errors.append(error)
            if errorCode not in INFORMATIONAL_ERROR_CODES:
                contract_event = self.contract_events.get(reqId)
                if contract_event:
                    contract_event.set()
                history_event = self.history_events.get(reqId)
                if history_event:
                    history_event.set()

        def discover(
            self,
            instrument: HistoricalInstrument,
            request_id: int,
            timeout: float,
        ) -> dict[str, Any]:
            self.contract_events[request_id] = threading.Event()
            self.contract_records[request_id] = []
            error_index = len(self.errors)
            request = Contract()
            request.symbol = instrument.ibkr_symbol
            request.secType = "FUT"
            request.exchange = instrument.exchange
            request.currency = "USD"
            if instrument.trading_class:
                request.tradingClass = instrument.trading_class
            request.includeExpired = True
            self.reqContractDetails(request_id, request)
            completed = self.contract_events[request_id].wait(timeout)
            if not completed:
                self.errors.append(
                    {
                        "request_id": request_id,
                        "code": -4,
                        "message": "contract discovery timeout",
                        "observed_at": utc_now(),
                    }
                )
            return {
                "symbol": instrument.symbol,
                "price_symbol": instrument.ibkr_symbol,
                "exchange": instrument.exchange,
                "data_multiplier": str(instrument.data_multiplier),
                "price_proxy": instrument.uses_price_proxy,
                "request_id": request_id,
                "include_expired": True,
                "completed": completed,
                "contracts": self.contract_records[request_id],
                "errors": [
                    error
                    for error in self.errors[error_index:]
                    if error.get("request_id") in (-1, request_id)
                ],
            }

        def request_chunk(
            self,
            contract_record_value: dict[str, Any],
            instrument: HistoricalInstrument,
            chunk: DateChunk,
            request_id: int,
            timeout: float,
        ) -> dict[str, Any]:
            self.history_events[request_id] = threading.Event()
            self.history_bars[request_id] = []
            error_index = len(self.errors)
            request = Contract()
            request.conId = int(contract_record_value["con_id"])
            request.symbol = contract_record_value["symbol"]
            request.localSymbol = contract_record_value["local_symbol"]
            request.secType = "FUT"
            request.exchange = contract_record_value.get("exchange") or instrument.exchange
            request.currency = "USD"
            request.multiplier = contract_record_value["multiplier"]
            if contract_record_value.get("trading_class"):
                request.tradingClass = contract_record_value["trading_class"]
            request.includeExpired = True

            end_exclusive = datetime.combine(
                chunk.end + timedelta(days=1), wall_time.min, timezone.utc
            )
            end_date_time = end_exclusive.strftime("%Y%m%d-%H:%M:%S")
            # A fixed one-week duration is the documented step size for five-minute
            # bars. Partial calendar windows are trimmed during derived processing.
            duration = HISTORICAL_REQUEST_DURATION
            started_at = utc_now()
            self.reqHistoricalData(
                request_id,
                request,
                end_date_time,
                duration,
                "5 mins",
                "TRADES",
                1 if instrument.raw_use_rth else 0,
                2,
                False,
                [],
            )
            completed = self.history_events[request_id].wait(timeout)
            if not completed:
                self.cancelHistoricalData(request_id)
                self.errors.append(
                    {
                        "request_id": request_id,
                        "code": -5,
                        "message": "historical data request timeout",
                        "observed_at": utc_now(),
                    }
                )
            return {
                "schema_version": 1,
                "mode": "read_only_historical_data_chunk",
                "started_at": started_at,
                "finished_at": utc_now(),
                "completed": completed,
                "contract": contract_record_value,
                "research_symbol": instrument.symbol,
                "price_symbol": instrument.ibkr_symbol,
                "price_proxy": instrument.uses_price_proxy,
                "request": {
                    "request_id": request_id,
                    "window_start": chunk.start.isoformat(),
                    "window_end": chunk.end.isoformat(),
                    "end_date_time_utc": end_date_time,
                    "duration": duration,
                    "bar_size": "5 mins",
                    "what_to_show": "TRADES",
                    "use_rth": instrument.raw_use_rth,
                    "format_date": "epoch_seconds",
                    "keep_up_to_date": False,
                },
                "response_range": self.history_ranges.get(request_id, {}),
                "bars": self.history_bars[request_id],
                "errors": [
                    error
                    for error in self.errors[error_index:]
                    if error.get("request_id") in (-1, request_id)
                ],
            }


else:

    class HistoricalCollectorApp:  # pragma: no cover - dependency error path
        def __init__(self) -> None:
            raise RuntimeError(
                "IBKR Python API is not installed. Run: py -m pip install -e \".[ibkr]\""
            ) from _IBAPI_IMPORT_ERROR


def _fatal_errors(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [error for error in errors if error.get("code") not in INFORMATIONAL_ERROR_CODES]


def acceptable_empty_history(payload: dict[str, Any]) -> bool:
    """Accept a completed empty week only when IBKR explicitly says it has no trades."""

    if not payload.get("completed") or payload.get("bars"):
        return False
    fatal = _fatal_errors(payload.get("errors", []))
    return bool(fatal) and all(
        error.get("code") == 162
        and "hmds query returned no data" in str(error.get("message", "")).lower()
        for error in fatal
    )


def history_request_succeeded(payload: dict[str, Any]) -> bool:
    return bool(
        payload.get("completed")
        and (not _fatal_errors(payload.get("errors", [])) or acceptable_empty_history(payload))
    )


def retryable_history_failure(payload: dict[str, Any]) -> bool:
    for error in payload.get("errors", []):
        code = error.get("code")
        message = str(error.get("message", "")).lower()
        if code == -5 or (code == 162 and "pacing" in message):
            return True
    return False


def collect_history(
    host: str,
    port: int,
    client_id: int,
    timeout: float,
    start_date: date,
    end_date: date,
    roll_days: int,
    session_policy: str,
    pace_seconds: float,
    max_attempts: int,
    retry_backoff_seconds: float,
    output_root: Path,
    symbols: str | Sequence[str] | None = None,
) -> tuple[Path, dict[str, Any]]:
    requested_symbols = normalize_symbols(symbols)
    instruments = {symbol: instrument_for(symbol) for symbol in requested_symbols}
    if start_date > end_date:
        raise ValueError("start date must be on or before end date")
    calendar_days = (end_date - start_date).days + 1
    if calendar_days > MAX_CALENDAR_DAYS:
        raise ValueError(f"date range cannot exceed {MAX_CALENDAR_DAYS} calendar days")
    if end_date > datetime.now(NEW_YORK).date():
        raise ValueError("end date cannot be in the future")
    if pace_seconds < 0:
        raise ValueError("pace_seconds cannot be negative")
    if not 1 <= max_attempts <= 3:
        raise ValueError("max_attempts must be between 1 and 3")
    if retry_backoff_seconds < 0:
        raise ValueError("retry_backoff_seconds cannot be negative")
    policy = SESSION_POLICIES[session_policy]
    run_directory = create_run_directory(output_root)
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "started_at": utc_now(),
        "mode": "read_only_historical_collection",
        "endpoint": {"host": host, "port": port, "client_id": client_id},
        "requested_symbols": list(requested_symbols),
        "instruments": {
            symbol: {
                "price_symbol": instrument.ibkr_symbol,
                "exchange": instrument.exchange,
                "data_multiplier": str(instrument.data_multiplier),
                "trading_multiplier": str(get_contract(symbol).dollars_per_point),
                "contract_months": list(instrument.contract_months),
                "raw_request_use_rth": instrument.raw_use_rth,
                "price_proxy": instrument.uses_price_proxy,
            }
            for symbol, instrument in instruments.items()
        },
        "date_range": {"start": start_date.isoformat(), "end": end_date.isoformat()},
        "roll_policy": {
            "name": "calendar_days_before_expiration",
            "roll_days": roll_days,
            "effective_on_roll_date": "next_eligible_contract",
        },
        "session_policy": {
            "name": policy.name,
            "time_zone": "America/New_York",
            "start_inclusive": policy.start.isoformat(timespec="minutes"),
            "end_exclusive": policy.end.isoformat(timespec="minutes"),
            "expected_five_minute_bars": policy.expected_five_minute_bars,
            "raw_request_use_rth": "per_instrument",
        },
        "pace_seconds": pace_seconds,
        "retry_policy": {
            "max_attempts": max_attempts,
            "retry_backoff_seconds": retry_backoff_seconds,
            "retryable_failures": ["request timeout", "IBKR pacing violation"],
        },
        "handshake": {"completed": False},
        "contract_discovery": {},
        "roll_schedule": {},
        "raw_requests": [],
        "recovered_request_ids": [],
        "accepted_empty_request_ids": [],
        "derived": {},
        "errors": [],
        "qualified": False,
        "qualification_reasons": [],
        "warnings": [],
    }
    app: HistoricalCollectorApp | None = None
    raw_by_symbol: dict[str, list[dict[str, Any]]] = {
        symbol: [] for symbol in requested_symbols
    }

    try:
        app = HistoricalCollectorApp()
        app.connect(host, port, client_id)
        network_thread = threading.Thread(target=app.run, name="ibkr-api", daemon=True)
        network_thread.start()
        if not app.handshake_event.wait(timeout):
            raise RuntimeError("API handshake timeout")
        manifest["handshake"] = app.handshake
        app.reqCurrentTime()

        request_id = 9300
        discovered: dict[str, list[dict[str, Any]]] = {}
        for symbol in requested_symbols:
            request_id += 1
            instrument = instruments[symbol]
            payload = app.discover(instrument, request_id, timeout)
            discovery_path = run_directory / "raw" / "contract-discovery" / f"{symbol}.json"
            write_json_exclusive(discovery_path, payload)
            manifest["contract_discovery"][symbol] = {
                "artifact": str(discovery_path.relative_to(run_directory)),
                "returned_contracts": len(payload["contracts"]),
            }
            if not payload["completed"] or _fatal_errors(payload["errors"]):
                raise RuntimeError(f"contract discovery failed for {symbol}")
            discovered[symbol] = payload["contracts"]
            manifest["roll_schedule"][symbol] = build_roll_schedule(
                discovered[symbol], symbol, start_date, end_date, roll_days
            )

        for symbol in requested_symbols:
            instrument = instruments[symbol]
            for window in manifest["roll_schedule"][symbol]:
                contract_value = window["contract"]
                window_start = date.fromisoformat(window["window_start"])
                window_end = date.fromisoformat(window["window_end"])
                for chunk in weekly_chunks(window_start, window_end):
                    payload: dict[str, Any] | None = None
                    failed_request_ids: list[int] = []
                    for attempt in range(1, max_attempts + 1):
                        request_id += 1
                        payload = app.request_chunk(
                            contract_value, instrument, chunk, request_id, timeout
                        )
                        filename = (
                            f"{request_id}-{contract_value['local_symbol']}-"
                            f"{chunk.start.isoformat()}_{chunk.end.isoformat()}-"
                            f"attempt-{attempt}.json"
                        )
                        raw_path = run_directory / "raw" / symbol / filename
                        write_json_exclusive(raw_path, payload)
                        succeeded = history_request_succeeded(payload)
                        accepted_empty = acceptable_empty_history(payload)
                        manifest["raw_requests"].append(
                            {
                                "request_id": request_id,
                                "attempt": attempt,
                                "succeeded": succeeded,
                                "symbol": symbol,
                                "price_symbol": instrument.ibkr_symbol,
                                "price_proxy": instrument.uses_price_proxy,
                                "local_symbol": contract_value["local_symbol"],
                                "window_start": chunk.start.isoformat(),
                                "window_end": chunk.end.isoformat(),
                                "bar_count": len(payload["bars"]),
                                "accepted_empty_no_data": accepted_empty,
                                "artifact": str(raw_path.relative_to(run_directory)),
                            }
                        )
                        if succeeded:
                            manifest["recovered_request_ids"].extend(failed_request_ids)
                            if accepted_empty:
                                manifest["accepted_empty_request_ids"].append(request_id)
                            raw_by_symbol[symbol].append(payload)
                            break
                        failed_request_ids.append(request_id)
                        if attempt >= max_attempts or not retryable_history_failure(payload):
                            break
                        if retry_backoff_seconds:
                            time.sleep(retry_backoff_seconds)
                    if payload is None or not history_request_succeeded(payload):
                        raise RuntimeError(
                            f"historical request failed for {contract_value['local_symbol']} "
                            f"{chunk.start} through {chunk.end} after {len(failed_request_ids)} attempt(s)"
                        )
                    if pace_seconds:
                        time.sleep(pace_seconds)

        summaries: dict[str, dict[str, Any]] = {}
        session_sets: dict[str, set[str]] = {}
        for symbol in requested_symbols:
            bars, summary = derive_continuous_bars(
                symbol,
                raw_by_symbol[symbol],
                manifest["roll_schedule"][symbol],
                policy,
            )
            csv_path = run_directory / "derived" / f"{symbol}-5min-{policy.name}.csv"
            summary_path = run_directory / "derived" / f"{symbol}-summary.json"
            write_csv_exclusive(csv_path, bars)
            write_json_exclusive(summary_path, summary)
            summary["csv_artifact"] = str(csv_path.relative_to(run_directory))
            summary["summary_artifact"] = str(summary_path.relative_to(run_directory))
            summaries[symbol] = summary
            session_sets[symbol] = set(summary["complete_sessions"])
        manifest["derived"] = summaries

        reasons: list[str] = []
        if app is None or not app.handshake.get("completed"):
            reasons.append("API handshake did not complete")
        recovered_ids = set(manifest["recovered_request_ids"])
        accepted_empty_ids = set(manifest["accepted_empty_request_ids"])
        fatal_errors = [
            error
            for error in _fatal_errors(app.errors if app else [])
            if error.get("request_id") not in recovered_ids | accepted_empty_ids
        ]
        if fatal_errors:
            reasons.append("one or more non-informational IBKR API errors occurred")
        if accepted_empty_ids:
            manifest["warnings"].append(
                f"accepted {len(accepted_empty_ids)} completed empty historical requests "
                "where IBKR explicitly reported no trade data"
            )
        for symbol in requested_symbols:
            summary = summaries[symbol]
            if not summary["complete_sessions"]:
                reasons.append(f"no complete derived sessions were produced for {symbol}")
            if summary["invalid_bars"]:
                reasons.append(f"invalid OHLCV bars were returned for {symbol}")
            if summary["conflicts"]:
                reasons.append(f"conflicting duplicate bars were returned for {symbol}")
            if not summary["timestamps_strictly_increasing"]:
                reasons.append(f"derived timestamps are not strictly increasing for {symbol}")
        common_sessions = (
            set.intersection(*(session_sets[symbol] for symbol in requested_symbols))
            if requested_symbols
            else set()
        )
        manifest["common_complete_sessions"] = sorted(common_sessions)
        if not common_sessions:
            reasons.append("requested symbols have no common complete session dates")
        elif any(session_sets[symbol] != common_sessions for symbol in requested_symbols):
            manifest["warnings"].append(
                "complete-session dates differ by symbol; portfolio research must use their intersection"
            )
        manifest["qualified"] = not reasons
        manifest["qualification_reasons"] = reasons
    except Exception as exc:
        manifest["qualification_reasons"].append(sanitize_text(exc))
    finally:
        if app is not None:
            if app.isConnected():
                app.disconnect()
            manifest["handshake"] = app.handshake
            manifest["broker_time_epoch"] = app.broker_time_epoch
            manifest["errors"] = app.errors
        manifest["finished_at"] = utc_now()
        write_json_exclusive(run_directory / "manifest.json", manifest)
    return run_directory, manifest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=4002)
    parser.add_argument("--client-id", type=int, default=920)
    parser.add_argument("--timeout", type=float, default=60.0)
    range_group = parser.add_mutually_exclusive_group()
    range_group.add_argument("--start-date", type=date.fromisoformat)
    range_group.add_argument("--days", type=int, default=30)
    parser.add_argument("--end-date", type=date.fromisoformat)
    parser.add_argument("--roll-days", type=int, default=8)
    parser.add_argument(
        "--symbols",
        default=",".join(DEFAULT_SYMBOLS),
        help="comma-separated research symbols",
    )
    parser.add_argument("--session-policy", choices=sorted(SESSION_POLICIES), default="cash_index")
    parser.add_argument("--pace-seconds", type=float, default=0.5)
    parser.add_argument("--max-attempts", type=int, default=2)
    parser.add_argument("--retry-backoff-seconds", type=float, default=15.0)
    parser.add_argument("--output-root", type=Path, default=Path("artifacts/ibkr-historical"))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    end_date = args.end_date or datetime.now(NEW_YORK).date()
    if args.start_date:
        start_date = args.start_date
    else:
        if args.days <= 0:
            raise SystemExit("--days must be greater than zero")
        start_date = end_date - timedelta(days=args.days - 1)
    run_directory, manifest = collect_history(
        args.host,
        args.port,
        args.client_id,
        args.timeout,
        start_date,
        end_date,
        args.roll_days,
        args.session_policy,
        args.pace_seconds,
        args.max_attempts,
        args.retry_backoff_seconds,
        args.output_root,
        args.symbols,
    )
    print(run_directory.resolve())
    print("QUALIFIED" if manifest["qualified"] else "NOT QUALIFIED")
    return 0 if manifest["qualified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
