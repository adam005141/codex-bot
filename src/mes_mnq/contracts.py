"""Immutable CME equity-index futures contract specifications."""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class FuturesContract:
    symbol: str
    description: str
    exchange: str
    currency: str
    tick_size: Decimal
    dollars_per_point: Decimal

    @property
    def tick_value(self) -> Decimal:
        return self.tick_size * self.dollars_per_point

    def risk_per_contract(self, stop_points: Decimal | str | float | int) -> Decimal:
        points = Decimal(str(stop_points))
        if points <= 0:
            raise ValueError("stop_points must be greater than zero")
        return points * self.dollars_per_point


CONTRACTS: dict[str, FuturesContract] = {
    "MES": FuturesContract(
        symbol="MES",
        description="Micro E-mini S&P 500",
        exchange="CME",
        currency="USD",
        tick_size=Decimal("0.25"),
        dollars_per_point=Decimal("5"),
    ),
    "MNQ": FuturesContract(
        symbol="MNQ",
        description="Micro E-mini Nasdaq-100",
        exchange="CME",
        currency="USD",
        tick_size=Decimal("0.25"),
        dollars_per_point=Decimal("2"),
    ),
    "ES": FuturesContract(
        symbol="ES",
        description="E-mini S&P 500",
        exchange="CME",
        currency="USD",
        tick_size=Decimal("0.25"),
        dollars_per_point=Decimal("50"),
    ),
    "NQ": FuturesContract(
        symbol="NQ",
        description="E-mini Nasdaq-100",
        exchange="CME",
        currency="USD",
        tick_size=Decimal("0.25"),
        dollars_per_point=Decimal("20"),
    ),
}


def get_contract(symbol: str) -> FuturesContract:
    try:
        return CONTRACTS[symbol.strip().upper()]
    except KeyError as exc:
        raise ValueError(f"unsupported contract symbol: {symbol!r}") from exc

