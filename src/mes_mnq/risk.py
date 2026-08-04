"""Pure position-sizing helpers; no broker or order-routing behavior."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR

from .contracts import get_contract


@dataclass(frozen=True)
class PositionSize:
    symbol: str
    contracts: int
    requested_risk: Decimal
    risk_per_contract: Decimal
    total_risk: Decimal
    unused_risk: Decimal


def size_for_risk(
    symbol: str,
    risk_budget: Decimal | str | float | int,
    stop_points: Decimal | str | float | int,
    *,
    max_contracts: int | None = None,
) -> PositionSize:
    """Return whole-contract size without ever exceeding the risk budget."""

    budget = Decimal(str(risk_budget))
    if budget <= 0:
        raise ValueError("risk_budget must be greater than zero")
    if max_contracts is not None and max_contracts < 0:
        raise ValueError("max_contracts cannot be negative")

    contract = get_contract(symbol)
    per_contract = contract.risk_per_contract(stop_points)
    count = int((budget / per_contract).to_integral_value(rounding=ROUND_FLOOR))
    if max_contracts is not None:
        count = min(count, max_contracts)

    total = per_contract * count
    return PositionSize(
        symbol=contract.symbol,
        contracts=count,
        requested_risk=budget,
        risk_per_contract=per_contract,
        total_risk=total,
        unused_risk=budget - total,
    )

