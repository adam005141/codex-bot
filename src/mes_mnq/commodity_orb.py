"""Long-only 60-minute-opening-range commodity ORB research strategy."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR
from typing import Sequence

from .backtest import BacktestConfig, BacktestResult, Bar, EntryOrder, OrderType, Side, StrategyContext, run_backtest
from .contracts import get_contract


@dataclass(frozen=True)
class CommodityOrbConfig:
    opening_range_bars: int = 2
    entry_window_bars: int = 4
    risk_budget: Decimal = Decimal("250")
    max_risk_mult: Decimal = Decimal("2")
    max_contracts: int = 20


class CommodityOrbStrategy:
    def __init__(self, symbol: str, config: CommodityOrbConfig | None = None):
        self.contract = get_contract(symbol)
        self.config = config or CommodityOrbConfig()
        self.attempted_sessions = set()

    def on_bar(self, context: StrategyContext):
        bar = context.bar
        session = bar.session_date
        session_bars = [candidate for candidate in context.bars if candidate.session_date == session]
        if (
            session in self.attempted_sessions
            or len(session_bars) != self.config.opening_range_bars
            or context.position is not None
            or context.pending_entry is not None
            or not context.can_submit_for_next_bar
        ):
            return None
        self.attempted_sessions.add(session)
        opening_high = max(candidate.high for candidate in session_bars)
        opening_low = min(candidate.low for candidate in session_bars)
        trigger = opening_high + self.contract.tick_size
        planned_risk = (trigger - opening_low) * self.contract.dollars_per_point
        if planned_risk <= 0 or planned_risk > self.config.risk_budget * self.config.max_risk_mult:
            return None
        contracts = max(
            1,
            int((self.config.risk_budget / planned_risk).to_integral_value(rounding=ROUND_FLOOR)),
        )
        return EntryOrder(
            side=Side.LONG,
            contracts=min(contracts, self.config.max_contracts),
            order_type=OrderType.STOP,
            trigger_price=trigger,
            stop_loss=opening_low,
            expires_after_bars=self.config.entry_window_bars,
            tag="commodity-orb-60m-long",
        )


def run_commodity_orb(
    bars: Sequence[Bar],
    config: CommodityOrbConfig | None = None,
    *,
    starting_equity: Decimal | str = Decimal("50000"),
) -> BacktestResult:
    if not bars:
        raise ValueError("bars cannot be empty")
    contract = get_contract(bars[0].symbol)
    return run_backtest(
        bars,
        CommodityOrbStrategy(contract.symbol, config),
        BacktestConfig(
            starting_equity=starting_equity,
            commission_per_contract_per_side=contract.commission_round_turn / 2,
            slippage_points=contract.tick_size,
            expected_bars_per_session=13,
            expected_bar_minutes=30,
            flatten_at_session_end=True,
        ),
    )


__all__ = ["CommodityOrbConfig", "CommodityOrbStrategy", "run_commodity_orb"]
