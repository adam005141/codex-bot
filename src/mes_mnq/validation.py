"""Pre-declared, strategy-neutral portfolio edge checks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Iterable, Sequence

from .backtest import Trade


def profit_factor(trades: Iterable[Trade]) -> Decimal | None:
    values = [trade.net_pnl for trade in trades]
    gross_profit = sum((value for value in values if value > 0), Decimal("0"))
    gross_loss = sum((value for value in values if value < 0), Decimal("0"))
    return gross_profit / abs(gross_loss) if gross_loss < 0 else None


@dataclass(frozen=True)
class EdgeGate:
    trade_count: int
    symbol_count: int
    full_profit_factor: Decimal | None
    oos_profit_factor: Decimal | None
    drop_top_20_profit_factor: Decimal | None
    yearly_net: dict[int, Decimal]
    minimum_sample_pass: bool
    multi_symbol_pass: bool
    full_profit_factor_pass: bool
    oos_pass: bool
    yearly_pass: bool
    fragility_pass: bool
    blow_rate_pass: bool | None

    @property
    def passed(self) -> bool:
        return all(
            (
                self.minimum_sample_pass,
                self.multi_symbol_pass,
                self.full_profit_factor_pass,
                self.oos_pass,
                self.yearly_pass,
                self.fragility_pass,
                self.blow_rate_pass is True,
            )
        )


def evaluate_edge_gate(
    trades: Sequence[Trade],
    *,
    oos_start: date | datetime | None = None,
    minimum_trades: int = 100,
    minimum_symbols: int = 3,
    minimum_profit_factor: Decimal = Decimal("1.20"),
    minimum_drop_top_profit_factor: Decimal = Decimal("1.10"),
    blow_rate_pass: bool | None = None,
) -> EdgeGate:
    ordered = sorted(trades, key=lambda trade: (trade.exit_time, trade.symbol))
    if oos_start is None:
        split = len(ordered) // 2
        oos = ordered[split:]
    else:
        cutoff = oos_start.date() if isinstance(oos_start, datetime) else oos_start
        oos = [trade for trade in ordered if trade.exit_time.date() >= cutoff]
    without_best = sorted(ordered, key=lambda trade: trade.net_pnl, reverse=True)[20:]
    yearly_net: dict[int, Decimal] = {}
    for trade in ordered:
        yearly_net[trade.exit_time.year] = yearly_net.get(trade.exit_time.year, Decimal("0")) + trade.net_pnl
    full_pf = profit_factor(ordered)
    oos_pf = profit_factor(oos)
    fragile_pf = profit_factor(without_best)
    symbols = {trade.symbol for trade in ordered}
    return EdgeGate(
        trade_count=len(ordered),
        symbol_count=len(symbols),
        full_profit_factor=full_pf,
        oos_profit_factor=oos_pf,
        drop_top_20_profit_factor=fragile_pf,
        yearly_net=yearly_net,
        minimum_sample_pass=len(ordered) >= minimum_trades,
        multi_symbol_pass=len(symbols) >= minimum_symbols,
        full_profit_factor_pass=full_pf is not None and full_pf >= minimum_profit_factor,
        oos_pass=oos_pf is not None and oos_pf >= minimum_profit_factor,
        yearly_pass=bool(yearly_net) and all(net >= 0 for net in yearly_net.values()),
        fragility_pass=fragile_pf is not None and fragile_pf >= minimum_drop_top_profit_factor,
        blow_rate_pass=blow_rate_pass,
    )


__all__ = ["EdgeGate", "evaluate_edge_gate", "profit_factor"]
