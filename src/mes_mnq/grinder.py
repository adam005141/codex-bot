"""Daily RSI-2 grinder research strategy; no order-routing behavior."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from typing import Sequence

from .backtest import BacktestConfig, BacktestResult, Bar, EntryOrder, Side, StrategyContext, run_backtest
from .contracts import FuturesContract, get_contract


@dataclass(frozen=True)
class GrinderConfig:
    rsi_period: int = 2
    rsi_buy: Decimal = Decimal("15")
    trend_sma: int = 200
    atr_period: int = 10
    stop_atr_mult: Decimal = Decimal("3")
    min_stop_atr_mult: Decimal = Decimal("1")
    risk_budget: Decimal = Decimal("250")
    max_risk_mult: Decimal = Decimal("2")
    max_contracts: int = 20
    skip_friday_entries: bool = True


def cutler_rsi(closes: Sequence[Decimal], period: int) -> Decimal | None:
    if period <= 0:
        raise ValueError("period must be positive")
    if len(closes) <= period:
        return None
    changes = [closes[index] - closes[index - 1] for index in range(len(closes) - period, len(closes))]
    gains = sum((max(change, Decimal("0")) for change in changes), Decimal("0"))
    losses = sum((max(-change, Decimal("0")) for change in changes), Decimal("0"))
    if losses == 0:
        return Decimal("100")
    return Decimal("100") - Decimal("100") / (Decimal("1") + gains / losses)


def simple_atr(bars: Sequence[Bar], period: int) -> Decimal | None:
    if period <= 0:
        raise ValueError("period must be positive")
    if len(bars) <= period:
        return None
    true_ranges: list[Decimal] = []
    for index in range(len(bars) - period, len(bars)):
        bar = bars[index]
        previous_close = bars[index - 1].close
        true_ranges.append(
            max(bar.high - bar.low, abs(bar.high - previous_close), abs(bar.low - previous_close))
        )
    return sum(true_ranges, Decimal("0")) / period


def _ceil_to_tick(value: Decimal, tick: Decimal) -> Decimal:
    return (value / tick).to_integral_value(rounding=ROUND_CEILING) * tick


def plan_grinder_entry(
    contract: FuturesContract,
    atr: Decimal,
    config: GrinderConfig,
) -> tuple[Decimal, int] | None:
    if atr <= 0:
        return None
    budget_stop = config.risk_budget / contract.dollars_per_point
    stop_distance = min(
        config.stop_atr_mult * atr,
        max(budget_stop, config.min_stop_atr_mult * atr),
    )
    stop_distance = _ceil_to_tick(stop_distance, contract.tick_size)
    one_contract_risk = stop_distance * contract.dollars_per_point
    if one_contract_risk > config.risk_budget * config.max_risk_mult:
        return None
    contracts = max(
        1,
        int((config.risk_budget / one_contract_risk).to_integral_value(rounding=ROUND_FLOOR)),
    )
    return stop_distance, min(contracts, config.max_contracts)


class GrinderStrategy:
    def __init__(self, symbol: str, config: GrinderConfig | None = None):
        self.contract = get_contract(symbol)
        self.config = config or GrinderConfig()

    def on_bar(self, context: StrategyContext):
        if not context.can_submit_for_next_bar or context.pending_entry is not None:
            return None
        bars = tuple(context.bars)
        current = bars[-1]
        if self.config.skip_friday_entries and current.session_date.weekday() == 4:
            return None
        if len(bars) < self.config.trend_sma:
            return None
        closes = [bar.close for bar in bars]
        rsi = cutler_rsi(closes, self.config.rsi_period)
        atr = simple_atr(bars, self.config.atr_period)
        sma = sum(closes[-self.config.trend_sma :], Decimal("0")) / self.config.trend_sma
        if rsi is None or atr is None or current.close <= sma or rsi >= self.config.rsi_buy:
            return None
        plan = plan_grinder_entry(self.contract, atr, self.config)
        if plan is None:
            return None
        stop_distance, contracts = plan
        return EntryOrder(
            side=Side.LONG,
            contracts=contracts,
            stop_distance=stop_distance,
            tag="grinder-rsi2",
        )


def run_grinder(
    bars: Sequence[Bar],
    config: GrinderConfig | None = None,
    *,
    starting_equity: Decimal | str = Decimal("50000"),
) -> BacktestResult:
    if not bars:
        raise ValueError("bars cannot be empty")
    contract = get_contract(bars[0].symbol)
    return run_backtest(
        bars,
        GrinderStrategy(contract.symbol, config),
        BacktestConfig(
            starting_equity=starting_equity,
            commission_per_contract_per_side=contract.commission_round_turn / 2,
            slippage_points=contract.tick_size,
            expected_bars_per_session=1,
            expected_bar_minutes=390,
            flatten_at_session_end=True,
            allow_session_boundary_entries=True,
        ),
    )


__all__ = [
    "GrinderConfig",
    "GrinderStrategy",
    "cutler_rsi",
    "plan_grinder_entry",
    "run_grinder",
    "simple_atr",
]
