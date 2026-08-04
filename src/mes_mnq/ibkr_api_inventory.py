"""Read-only Interactive Brokers API handshake and futures contract inventory."""

from __future__ import annotations

import argparse
import json
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence


SYMBOLS = ("MES", "MNQ", "ES", "NQ")
INFORMATIONAL_ERROR_CODES = {1102, 2104, 2106, 2107, 2108, 2158}
_ACCOUNT_TOKEN = re.compile(r"\b(?:DU|U|F|FA|DF|I|M)\d{5,}\b", re.IGNORECASE)

try:
    from ibapi.client import EClient
    from ibapi.contract import Contract
    from ibapi.wrapper import EWrapper

    _IBAPI_IMPORT_ERROR: Exception | None = None
except Exception as exc:  # pragma: no cover - exercised on machines without IB API
    EClient = None  # type: ignore[assignment]
    EWrapper = object  # type: ignore[assignment,misc]
    Contract = None  # type: ignore[assignment]
    _IBAPI_IMPORT_ERROR = exc


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sanitize_text(value: Any) -> str:
    """Remove strings that resemble IBKR account identifiers."""

    text = str(value).replace("\r", " ").replace("\n", " ")
    return _ACCOUNT_TOKEN.sub("[REDACTED_ACCOUNT]", text)[:1000]


def qualification(result: dict[str, Any]) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    if not result.get("handshake", {}).get("completed"):
        reasons.append("API handshake did not complete")

    contracts = result.get("contracts", {})
    for symbol in SYMBOLS:
        if not contracts.get(symbol):
            reasons.append(f"no contract details returned for {symbol}")

    fatal_errors = [
        error
        for error in result.get("errors", [])
        if error.get("code") not in INFORMATIONAL_ERROR_CODES
    ]
    if fatal_errors:
        reasons.append("one or more non-informational API errors occurred")
    return not reasons, reasons


def contract_to_dict(details: Any) -> dict[str, Any]:
    contract = details.contract
    return {
        "con_id": getattr(contract, "conId", None),
        "symbol": getattr(contract, "symbol", None),
        "local_symbol": getattr(contract, "localSymbol", None),
        "security_type": getattr(contract, "secType", None),
        "expiration": getattr(contract, "lastTradeDateOrContractMonth", None),
        "exchange": getattr(contract, "exchange", None),
        "primary_exchange": getattr(contract, "primaryExchange", None),
        "currency": getattr(contract, "currency", None),
        "multiplier": getattr(contract, "multiplier", None),
        "trading_class": getattr(contract, "tradingClass", None),
        "market_name": getattr(details, "marketName", None),
        "long_name": getattr(details, "longName", None),
        "minimum_tick": getattr(details, "minTick", None),
        "time_zone": getattr(details, "timeZoneId", None),
        "valid_exchanges": getattr(details, "validExchanges", None),
    }


if EClient is not None:

    class InventoryApp(EWrapper, EClient):  # type: ignore[misc]
        """IB API client restricted to handshake, time, and contract metadata."""

        def __init__(self) -> None:
            EWrapper.__init__(self)
            EClient.__init__(self, self)
            self.handshake_event = threading.Event()
            self.contract_end_events: dict[int, threading.Event] = {}
            self.request_symbols: dict[int, str] = {}
            self.result: dict[str, Any] = {
                "schema_version": 1,
                "started_at": utc_now(),
                "mode": "read_only_contract_inventory",
                "requested_symbols": list(SYMBOLS),
                "handshake": {"completed": False},
                "contracts": {symbol: [] for symbol in SYMBOLS},
                "errors": [],
            }

        def nextValidId(self, orderId: int) -> None:  # noqa: N802 - IB API callback
            # Receipt proves the handshake completed. The order id is deliberately
            # not retained because this tool never submits orders.
            self.result["handshake"]["completed"] = True
            self.result["handshake"]["completed_at"] = utc_now()
            self.result["handshake"]["server_version"] = self.serverVersion()
            self.result["handshake"]["connection_time"] = sanitize_text(self.twsConnectionTime())
            self.handshake_event.set()

        def managedAccounts(self, accountsList: str) -> None:  # noqa: N802
            # TWS may send this automatically after connecting. Never retain it.
            return None

        def currentTime(self, broker_time: int) -> None:  # noqa: N802
            self.result["broker_time_epoch"] = broker_time

        def contractDetails(self, reqId: int, details: Any) -> None:  # noqa: N802
            symbol = self.request_symbols.get(reqId)
            if symbol:
                self.result["contracts"][symbol].append(contract_to_dict(details))

        def contractDetailsEnd(self, reqId: int) -> None:  # noqa: N802
            event = self.contract_end_events.get(reqId)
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

        def connectionClosed(self) -> None:  # noqa: N802
            self.result["connection_closed_at"] = utc_now()

        def request_inventory(self) -> None:
            self.reqCurrentTime()
            for offset, symbol in enumerate(SYMBOLS, start=1):
                request_id = 9100 + offset
                self.request_symbols[request_id] = symbol
                self.contract_end_events[request_id] = threading.Event()
                contract = Contract()
                contract.symbol = symbol
                contract.secType = "FUT"
                contract.exchange = "CME"
                contract.currency = "USD"
                self.reqContractDetails(request_id, contract)


else:

    class InventoryApp:  # pragma: no cover - simple dependency error path
        def __init__(self) -> None:
            raise RuntimeError(
                "IBKR Python API is not installed. Run: py -m pip install -e \".[ibkr]\""
            ) from _IBAPI_IMPORT_ERROR


def run_inventory(host: str, port: int, client_id: int, timeout: float) -> dict[str, Any]:
    app = InventoryApp()
    app.result["endpoint"] = {"host": host, "port": port, "client_id": client_id}

    try:
        app.connect(host, port, client_id)
        network_thread = threading.Thread(target=app.run, name="ibkr-api", daemon=True)
        network_thread.start()

        if not app.handshake_event.wait(timeout):
            app.result["errors"].append(
                {"request_id": -1, "code": -1, "message": "handshake timeout", "observed_at": utc_now()}
            )
        else:
            app.request_inventory()
            deadline = time.monotonic() + timeout
            for event in app.contract_end_events.values():
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not event.wait(remaining):
                    break
    finally:
        if app.isConnected():
            app.disconnect()
        app.result["finished_at"] = utc_now()

    qualified, reasons = qualification(app.result)
    app.result["qualified"] = qualified
    app.result["qualification_reasons"] = reasons
    return app.result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=4002)
    parser.add_argument("--client-id", type=int, default=918)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--output", type=Path, default=Path("artifacts/ibkr-api-inventory.json"))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = run_inventory(args.host, args.port, args.client_id, args.timeout)
    except Exception as exc:
        result = {
            "schema_version": 1,
            "started_at": utc_now(),
            "finished_at": utc_now(),
            "mode": "read_only_contract_inventory",
            "endpoint": {"host": args.host, "port": args.port, "client_id": args.client_id},
            "requested_symbols": list(SYMBOLS),
            "handshake": {"completed": False},
            "contracts": {symbol: [] for symbol in SYMBOLS},
            "errors": [{"request_id": -1, "code": -1, "message": sanitize_text(exc)}],
            "qualified": False,
            "qualification_reasons": ["inventory raised an exception"],
        }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(args.output.resolve())
    print("QUALIFIED" if result["qualified"] else "NOT QUALIFIED")
    return 0 if result["qualified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

