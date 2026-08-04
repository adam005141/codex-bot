"""Pure evaluators for the dated Topstep rules snapshot.

These helpers are advisory research checks. They do not replace Topstep's current
dashboard, agreement, or risk engine.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable


@dataclass(frozen=True)
class ConsistencyResult:
    eligible: bool
    best_day: Decimal
    total_profit: Decimal
    ratio: Decimal | None
    limit: Decimal
    required_total_profit: Decimal


def evaluate_consistency(
    daily_net_profit: Iterable[Decimal | str | float | int],
    *,
    limit: Decimal | str | float = Decimal("0.50"),
    minimum_days: int = 1,
) -> ConsistencyResult:
    """Evaluate best-day / total-profit consistency without rounding."""

    values = tuple(Decimal(str(value)) for value in daily_net_profit)
    threshold = Decimal(str(limit))
    if not Decimal("0") < threshold <= Decimal("1"):
        raise ValueError("limit must be greater than zero and at most one")
    if minimum_days < 1:
        raise ValueError("minimum_days must be at least one")

    best_day = max(values, default=Decimal("0"))
    total = sum(values, Decimal("0"))
    required_total = max(Decimal("0"), best_day / threshold)
    ratio = best_day / total if total > 0 else None
    eligible = (
        len(values) >= minimum_days
        and total > 0
        and best_day > 0
        and ratio is not None
        and ratio <= threshold
    )
    return ConsistencyResult(
        eligible=eligible,
        best_day=best_day,
        total_profit=total,
        ratio=ratio,
        limit=threshold,
        required_total_profit=required_total,
    )


def combine_target(best_day: Decimal | str | float | int, stated_target: Decimal | str | float | int) -> Decimal:
    """Return the larger of the stated target and the target implied by 50% consistency."""

    best = Decimal(str(best_day))
    target = Decimal(str(stated_target))
    if best < 0 or target <= 0:
        raise ValueError("best_day cannot be negative and stated_target must be positive")
    return max(target, best / Decimal("0.50"))


def standard_xfa_winning_days(
    daily_net_profit: Iterable[Decimal | str | float | int],
    *,
    threshold: Decimal | str | float = Decimal("150"),
) -> int:
    minimum = Decimal(str(threshold))
    if minimum <= 0:
        raise ValueError("threshold must be positive")
    return sum(1 for value in daily_net_profit if Decimal(str(value)) >= minimum)

