"""Run the grinder and commodity ORB as separate read-only research portfolios."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping, Sequence

from .commodity_orb import run_commodity_orb
from .derivations import aggregate_daily_bars, aggregate_intraday_bars, load_portfolio_five_minute
from .grinder import run_grinder
from .instruments import COMMODITY_ORB_SYMBOLS, GRINDER_SYMBOLS
from .validation import evaluate_edge_gate


def _json_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime,)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def _result_summary(result) -> dict[str, Any]:
    return {
        "metrics": _json_value(asdict(result.metrics)),
        "trades": [_json_value(asdict(trade)) for trade in result.trades],
        "canceled_entry_count": result.canceled_entry_count,
    }


def run_grinder_portfolio(run_directory: Path | str) -> dict[str, Any]:
    five_minute = load_portfolio_five_minute(run_directory, GRINDER_SYMBOLS)
    daily = {symbol: aggregate_daily_bars(bars) for symbol, bars in five_minute.items()}
    results = {symbol: run_grinder(bars) for symbol, bars in daily.items()}
    trades = tuple(trade for result in results.values() for trade in result.trades)
    sessions = sorted({bar.session_date for bars in daily.values() for bar in bars})
    gate = evaluate_edge_gate(
        trades,
        oos_start=sessions[len(sessions) // 2],
        blow_rate_pass=None,
    )
    session_count = len(next(iter(daily.values())))
    return {
        "job": "daily-rsi2-grinder",
        "symbols": list(GRINDER_SYMBOLS),
        "session_count": session_count,
        "warmup_ready": session_count >= 200,
        "status": "REVALIDATION_PENDING" if session_count < 200 else "RESEARCH_ONLY",
        "per_symbol": {symbol: _result_summary(result) for symbol, result in results.items()},
        "edge_gate": _json_value(asdict(gate) | {"passed": gate.passed}),
        "notes": [
            "This exact-futures cash-session run is separate from the older long-history validation.",
            "No account sizing or Monte Carlo conclusion is authorized by this report.",
        ],
    }


def run_commodity_orb_portfolio(run_directory: Path | str) -> dict[str, Any]:
    five_minute = load_portfolio_five_minute(run_directory, COMMODITY_ORB_SYMBOLS)
    thirty_minute = {
        symbol: aggregate_intraday_bars(bars) for symbol, bars in five_minute.items()
    }
    results = {symbol: run_commodity_orb(bars) for symbol, bars in thirty_minute.items()}
    trades = tuple(trade for result in results.values() for trade in result.trades)
    sessions = sorted({bar.session_date for bars in thirty_minute.values() for bar in bars})
    gate = evaluate_edge_gate(
        trades,
        oos_start=sessions[len(sessions) // 2],
        blow_rate_pass=None,
    )
    session_count = len(next(iter(thirty_minute.values()))) // 13
    return {
        "job": "commodity-orb-60m-long",
        "symbols": list(COMMODITY_ORB_SYMBOLS),
        "session_count": session_count,
        "status": "EDGE_GATE_FAILED_OR_INCOMPLETE" if not gate.passed else "EDGE_GATE_PASSED",
        "per_symbol": {symbol: _result_summary(result) for symbol, result in results.items()},
        "edge_gate": _json_value(asdict(gate) | {"passed": gate.passed}),
        "notes": [
            "The blow-rate gate is intentionally pending; passed cannot become true until it is run.",
            "Sizing and Monte Carlo remain blocked until every pre-declared edge gate passes.",
        ],
    }


def run_portfolios(run_directory: Path | str, jobs: Sequence[str]) -> dict[str, Any]:
    selected = set(jobs)
    report: dict[str, Any] = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_run": str(Path(run_directory).resolve()),
        "safety": "research-only; no broker orders or account requests",
    }
    if "grinder" in selected:
        report["grinder"] = run_grinder_portfolio(run_directory)
    if "orb" in selected:
        report["commodity_orb"] = run_commodity_orb_portfolio(run_directory)
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_directory", type=Path)
    parser.add_argument("--jobs", default="grinder,orb")
    parser.add_argument("--output", type=Path)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    jobs = tuple(part.strip().lower() for part in args.jobs.split(",") if part.strip())
    unknown = set(jobs) - {"grinder", "orb"}
    if not jobs or unknown:
        raise SystemExit(f"--jobs must contain grinder and/or orb; unknown={sorted(unknown)}")
    report = run_portfolios(args.run_directory, jobs)
    output = args.output or args.run_directory / "derived" / "portfolio-research.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, sort_keys=True)
        stream.write("\n")
    print(output.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "run_commodity_orb_portfolio",
    "run_grinder_portfolio",
    "run_portfolios",
]
