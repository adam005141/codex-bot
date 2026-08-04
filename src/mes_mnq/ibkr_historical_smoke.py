"""Read-only IBKR historical-data smoke test for MES and MNQ."""

from __future__ import annotations

import argparse
import json
import math
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from .ibkr_api_inventory import INFORMATIONAL_ERROR_CODES, sanitize_text, utc_now


SYMBOLS = ("MES", "MNQ")
DEFAULT_LOCAL_SYMBOLS = {"MES": "MESU6", "MNQ": "MNQU6"}
EXPECTED_RTH_5_MINUTE_BARS = 90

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


def _epoch_seconds(value: Any) -> int:
    text = str(value).strip()
    if not text.isdigit():
        raise ValueError(f"unexpected historical-bar timestamp: {text!r}")
    return int(text)


def bar_to_dict(bar: Any) -> dict[str, Any]:
    epoch = _epoch_seconds(bar.date)
    return {
        "time_epoch": epoch,
        "time_utc": datetime.fromtimestamp(epoch, timezone.utc).isoformat(),
        "open": float(bar.open),
        "high": float(bar.high),
        "low": float(bar.low),
        "close": float(bar.close),
        "volume": float(bar.volume),
        "weighted_average_price": float(getattr(bar, "average", getattr(bar, "wap", 0.0))),
        "trade_count": int(bar.barCount),
    }


def validate_bar(bar: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    prices = [bar.get(field) for field in ("open", "high", "low", "close")]
    if any(not isinstance(value, (int, float)) or not math.isfinite(value) for value in prices):
        return ["one or more OHLC values are not finite numbers"]

    open_price, high, low, close = (float(value) for value in prices)
    if high < max(open_price, low, close):
        reasons.append("high is below another OHLC value")
    if low > min(open_price, high, close):
        reasons.append("low is above another OHLC value")
    volume = bar.get("volume")
    if not isinstance(volume, (int, float)) or not math.isfinite(volume) or volume < 0:
        reasons.append("volume is missing, non-finite, or negative")
    return reasons


def summarize_bars(
    bars: list[dict[str, Any]], expected_bars: int = EXPECTED_RTH_5_MINUTE_BARS
) -> dict[str, Any]:
    epochs = [int(bar["time_epoch"]) for bar in bars]
    session_counts = Counter(
        datetime.fromtimestamp(epoch, timezone.utc).date().isoformat() for epoch in epochs
    )
    complete_sessions = sorted(
        session for session, count in session_counts.items() if count == expected_bars
    )
    invalid_bars: list[dict[str, Any]] = []
    for index, bar in enumerate(bars):
        reasons = validate_bar(bar)
        if reasons:
            invalid_bars.append({"index": index, "reasons": reasons})

    return {
        "bar_count": len(bars),
        "first_time_utc": bars[0]["time_utc"] if bars else None,
        "last_time_utc": bars[-1]["time_utc"] if bars else None,
        "timestamps_strictly_increasing": all(
            earlier < later for earlier, later in zip(epochs, epochs[1:])
        ),
        "session_bar_counts_utc": dict(sorted(session_counts.items())),
        "expected_complete_session_bars": expected_bars,
        "latest_complete_session_utc": complete_sessions[-1] if complete_sessions else None,
        "invalid_bars": invalid_bars,
    }


def qualification(result: dict[str, Any]) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    if not result.get("handshake", {}).get("completed"):
        reasons.append("API handshake did not complete")

    bars_by_symbol = result.get("bars", {})
    validations = result.get("validation", {})
    complete_session_dates: list[str] = []
    for symbol in SYMBOLS:
        if not bars_by_symbol.get(symbol):
            reasons.append(f"no historical bars returned for {symbol}")
            continue
        validation = validations.get(symbol, {})
        if not validation.get("timestamps_strictly_increasing"):
            reasons.append(f"historical timestamps are not strictly increasing for {symbol}")
        if validation.get("invalid_bars"):
            reasons.append(f"one or more invalid OHLCV bars occurred for {symbol}")
        complete_session = validation.get("latest_complete_session_utc")
        if not complete_session:
            expected_bars = validation.get(
                "expected_complete_session_bars", EXPECTED_RTH_5_MINUTE_BARS
            )
            reasons.append(
                f"no complete {expected_bars}-bar IBKR RTH session returned for {symbol}"
            )
        else:
            complete_session_dates.append(str(complete_session))

    if len(complete_session_dates) == len(SYMBOLS) and len(set(complete_session_dates)) != 1:
        reasons.append("MES and MNQ did not return the same latest complete RTH session")

    fatal_errors = [
        error
        for error in result.get("errors", [])
        if error.get("code") not in INFORMATIONAL_ERROR_CODES
    ]
    if fatal_errors:
        reasons.append("one or more non-informational API errors occurred")
    return not reasons, reasons


if EClient is not None:

    class HistoricalSmokeApp(EWrapper, EClient):  # type: ignore[misc]
        """IB API client restricted to historical MES/MNQ market-data requests."""

        def __init__(self, local_symbols: dict[str, str], expected_bars: int) -> None:
            EWrapper.__init__(self)
            EClient.__init__(self, self)
            self.handshake_event = threading.Event()
            self.history_end_events: dict[int, threading.Event] = {}
            self.request_symbols: dict[int, str] = {}
            self.expected_bars = expected_bars
            self.result: dict[str, Any] = {
                "schema_version": 1,
                "started_at": utc_now(),
                "mode": "read_only_historical_data_smoke_test",
                "requested_symbols": list(SYMBOLS),
                "local_symbols": dict(local_symbols),
                "handshake": {"completed": False},
                "requests": {},
                "bars": {symbol: [] for symbol in SYMBOLS},
                "validation": {},
                "errors": [],
            }

        def nextValidId(self, orderId: int) -> None:  # noqa: N802
            self.result["handshake"] = {
                "completed": True,
                "completed_at": utc_now(),
                "server_version": self.serverVersion(),
                "connection_time": sanitize_text(self.twsConnectionTime()),
            }
            self.handshake_event.set()

        def managedAccounts(self, accountsList: str) -> None:  # noqa: N802
            # TWS sends this automatically. Never retain account identifiers.
            return None

        def currentTime(self, broker_time: int) -> None:  # noqa: N802
            self.result["broker_time_epoch"] = broker_time

        def historicalData(self, reqId: int, bar: Any) -> None:  # noqa: N802
            symbol = self.request_symbols.get(reqId)
            if symbol:
                self.result["bars"][symbol].append(bar_to_dict(bar))

        def historicalDataEnd(self, reqId: int, start: str, end: str) -> None:  # noqa: N802
            symbol = self.request_symbols.get(reqId)
            if symbol:
                self.result["requests"][symbol]["response_start"] = sanitize_text(start)
                self.result["requests"][symbol]["response_end"] = sanitize_text(end)
            event = self.history_end_events.get(reqId)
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
            self.result["errors"].append(error)
            if errorCode not in INFORMATIONAL_ERROR_CODES:
                event = self.history_end_events.get(reqId)
                if event:
                    event.set()

        def connectionClosed(self) -> None:  # noqa: N802
            self.result["connection_closed_at"] = utc_now()

        def request_history(self, duration: str) -> None:
            self.reqCurrentTime()
            for offset, symbol in enumerate(SYMBOLS, start=1):
                request_id = 9200 + offset
                local_symbol = self.result["local_symbols"][symbol]
                self.request_symbols[request_id] = symbol
                self.history_end_events[request_id] = threading.Event()
                self.result["requests"][symbol] = {
                    "request_id": request_id,
                    "local_symbol": local_symbol,
                    "end_date_time": "latest available",
                    "duration": duration,
                    "bar_size": "5 mins",
                    "what_to_show": "TRADES",
                    "regular_trading_hours_only": True,
                    "format_date": "epoch_seconds",
                    "keep_up_to_date": False,
                }

                contract = Contract()
                contract.symbol = symbol
                contract.localSymbol = local_symbol
                contract.secType = "FUT"
                contract.exchange = "CME"
                contract.currency = "USD"
                self.reqHistoricalData(
                    request_id,
                    contract,
                    "",
                    duration,
                    "5 mins",
                    "TRADES",
                    1,
                    2,
                    False,
                    [],
                )


else:

    class HistoricalSmokeApp:  # pragma: no cover - simple dependency error path
        def __init__(self, local_symbols: dict[str, str], expected_bars: int) -> None:
            raise RuntimeError(
                "IBKR Python API is not installed. Run: py -m pip install -e \".[ibkr]\""
            ) from _IBAPI_IMPORT_ERROR


def run_smoke_test(
    host: str,
    port: int,
    client_id: int,
    timeout: float,
    local_symbols: dict[str, str],
    duration: str,
    expected_bars: int,
) -> dict[str, Any]:
    app = HistoricalSmokeApp(local_symbols, expected_bars)
    app.result["endpoint"] = {"host": host, "port": port, "client_id": client_id}

    try:
        app.connect(host, port, client_id)
        network_thread = threading.Thread(target=app.run, name="ibkr-api", daemon=True)
        network_thread.start()

        if not app.handshake_event.wait(timeout):
            app.result["errors"].append(
                {
                    "request_id": -1,
                    "code": -1,
                    "message": "handshake timeout",
                    "observed_at": utc_now(),
                }
            )
        else:
            app.request_history(duration)
            deadline = time.monotonic() + timeout
            for event in app.history_end_events.values():
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not event.wait(remaining):
                    app.result["errors"].append(
                        {
                            "request_id": -1,
                            "code": -2,
                            "message": "historical data request timeout",
                            "observed_at": utc_now(),
                        }
                    )
                    break
    finally:
        if app.isConnected():
            app.disconnect()
        app.result["finished_at"] = utc_now()

    for symbol in SYMBOLS:
        app.result["validation"][symbol] = summarize_bars(
            app.result["bars"][symbol], expected_bars
        )
    qualified, reasons = qualification(app.result)
    app.result["qualified"] = qualified
    app.result["qualification_reasons"] = reasons
    return app.result


def default_output_path() -> Path:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    return Path("artifacts/ibkr-historical-smoke") / f"{timestamp}.json"


def write_result(path: Path, result: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, sort_keys=True)
        stream.write("\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=4002)
    parser.add_argument("--client-id", type=int, default=919)
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--mes-local-symbol", default=DEFAULT_LOCAL_SYMBOLS["MES"])
    parser.add_argument("--mnq-local-symbol", default=DEFAULT_LOCAL_SYMBOLS["MNQ"])
    parser.add_argument("--duration", default="3 D")
    parser.add_argument("--expected-bars", type=int, default=EXPECTED_RTH_5_MINUTE_BARS)
    parser.add_argument("--output", type=Path)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    output = args.output or default_output_path()
    local_symbols = {"MES": args.mes_local_symbol, "MNQ": args.mnq_local_symbol}
    try:
        result = run_smoke_test(
            args.host,
            args.port,
            args.client_id,
            args.timeout,
            local_symbols,
            args.duration,
            args.expected_bars,
        )
    except Exception as exc:
        result = {
            "schema_version": 1,
            "started_at": utc_now(),
            "finished_at": utc_now(),
            "mode": "read_only_historical_data_smoke_test",
            "endpoint": {"host": args.host, "port": args.port, "client_id": args.client_id},
            "requested_symbols": list(SYMBOLS),
            "local_symbols": local_symbols,
            "handshake": {"completed": False},
            "bars": {symbol: [] for symbol in SYMBOLS},
            "validation": {},
            "errors": [{"request_id": -1, "code": -1, "message": sanitize_text(exc)}],
            "qualified": False,
            "qualification_reasons": ["historical-data smoke test raised an exception"],
        }

    write_result(output, result)
    print(output.resolve())
    print("QUALIFIED" if result["qualified"] else "NOT QUALIFIED")
    return 0 if result["qualified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
