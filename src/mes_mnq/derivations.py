"""Deterministic in-memory timeframe derivations from immutable five-minute bars."""

from __future__ import annotations

import csv
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from .backtest import Bar, load_derived_bars, validate_bars


BAR_FIELDS = (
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


def _aggregate_chunk(chunk: Sequence[Bar]) -> Bar:
    if not chunk:
        raise ValueError("cannot aggregate an empty bar chunk")
    if len({bar.symbol for bar in chunk}) != 1 or len({bar.local_symbol for bar in chunk}) != 1:
        raise ValueError("an aggregate bar cannot cross symbols or futures contracts")
    volume = sum((bar.volume for bar in chunk), Decimal("0"))
    if volume > 0:
        wap = sum(
            (bar.weighted_average_price * bar.volume for bar in chunk), Decimal("0")
        ) / volume
    else:
        wap = sum((bar.weighted_average_price for bar in chunk), Decimal("0")) / len(chunk)
    first = chunk[0]
    return Bar(
        symbol=first.symbol,
        local_symbol=first.local_symbol,
        con_id=first.con_id,
        expiration=first.expiration,
        session_date=first.session_date,
        time_epoch=first.time_epoch,
        time_utc=first.time_utc,
        time_et=first.time_et,
        open=first.open,
        high=max(bar.high for bar in chunk),
        low=min(bar.low for bar in chunk),
        close=chunk[-1].close,
        volume=volume,
        weighted_average_price=wap,
        trade_count=sum(bar.trade_count for bar in chunk),
    )


def aggregate_intraday_bars(
    bars: Sequence[Bar],
    *,
    source_minutes: int = 5,
    target_minutes: int = 30,
    expected_source_bars: int = 78,
) -> tuple[Bar, ...]:
    if target_minutes <= source_minutes or target_minutes % source_minutes:
        raise ValueError("target_minutes must be a larger multiple of source_minutes")
    validate_bars(
        bars,
        expected_bars_per_session=expected_source_bars,
        expected_bar_minutes=source_minutes,
    )
    per_target = target_minutes // source_minutes
    if expected_source_bars % per_target:
        raise ValueError("a complete source session must divide evenly into target bars")
    sessions: dict[date, list[Bar]] = defaultdict(list)
    for bar in bars:
        sessions[bar.session_date].append(bar)
    output: list[Bar] = []
    for session_bars in sessions.values():
        for offset in range(0, len(session_bars), per_target):
            output.append(_aggregate_chunk(session_bars[offset : offset + per_target]))
    validate_bars(
        output,
        expected_bars_per_session=expected_source_bars // per_target,
        expected_bar_minutes=target_minutes,
    )
    return tuple(output)


def aggregate_daily_bars(
    bars: Sequence[Bar],
    *,
    expected_source_bars: int = 78,
) -> tuple[Bar, ...]:
    validate_bars(bars, expected_bars_per_session=expected_source_bars)
    sessions: dict[date, list[Bar]] = defaultdict(list)
    for bar in bars:
        sessions[bar.session_date].append(bar)
    output = tuple(_aggregate_chunk(session_bars) for session_bars in sessions.values())
    validate_bars(output, expected_bars_per_session=1)
    return output


def common_session_dates(bars_by_symbol: Mapping[str, Sequence[Bar]]) -> tuple[date, ...]:
    if not bars_by_symbol:
        return ()
    sets = [{bar.session_date for bar in bars} for bars in bars_by_symbol.values()]
    return tuple(sorted(set.intersection(*sets)))


def align_common_sessions(
    bars_by_symbol: Mapping[str, Sequence[Bar]],
) -> dict[str, tuple[Bar, ...]]:
    common = set(common_session_dates(bars_by_symbol))
    if not common:
        raise ValueError("portfolio symbols have no common sessions")
    return {
        symbol: tuple(bar for bar in bars if bar.session_date in common)
        for symbol, bars in bars_by_symbol.items()
    }


def bar_to_mapping(bar: Bar) -> dict[str, object]:
    return {
        "symbol": bar.symbol,
        "local_symbol": bar.local_symbol,
        "con_id": bar.con_id,
        "expiration": bar.expiration.isoformat(),
        "session_date": bar.session_date.isoformat(),
        "time_epoch": bar.time_epoch,
        "time_utc": bar.time_utc.isoformat(),
        "time_et": bar.time_et.isoformat(),
        "open": str(bar.open),
        "high": str(bar.high),
        "low": str(bar.low),
        "close": str(bar.close),
        "volume": str(bar.volume),
        "weighted_average_price": str(bar.weighted_average_price),
        "trade_count": bar.trade_count,
    }


def write_bars_exclusive(path: Path | str, bars: Iterable[Bar]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=BAR_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(bar_to_mapping(bar) for bar in bars)


def load_portfolio_five_minute(
    run_directory: Path | str,
    symbols: Sequence[str],
    *,
    session_policy: str = "cash_index",
) -> dict[str, tuple[Bar, ...]]:
    root = Path(run_directory)
    loaded = {
        symbol: load_derived_bars(
            root / "derived" / f"{symbol}-5min-{session_policy}.csv"
        )
        for symbol in symbols
    }
    return align_common_sessions(loaded)


__all__ = [
    "BAR_FIELDS",
    "aggregate_daily_bars",
    "aggregate_intraday_bars",
    "align_common_sessions",
    "bar_to_mapping",
    "common_session_dates",
    "load_portfolio_five_minute",
    "write_bars_exclusive",
]
