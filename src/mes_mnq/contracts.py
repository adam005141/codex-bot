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
    commission_round_turn: Decimal = Decimal("0")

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
        commission_round_turn=Decimal("1.52"),
    ),
    "MNQ": FuturesContract(
        symbol="MNQ",
        description="Micro E-mini Nasdaq-100",
        exchange="CME",
        currency="USD",
        tick_size=Decimal("0.25"),
        dollars_per_point=Decimal("2"),
        commission_round_turn=Decimal("1.52"),
    ),
    "ES": FuturesContract(
        symbol="ES",
        description="E-mini S&P 500",
        exchange="CME",
        currency="USD",
        tick_size=Decimal("0.25"),
        dollars_per_point=Decimal("50"),
        commission_round_turn=Decimal("3.10"),
    ),
    "NQ": FuturesContract(
        symbol="NQ",
        description="E-mini Nasdaq-100",
        exchange="CME",
        currency="USD",
        tick_size=Decimal("0.25"),
        dollars_per_point=Decimal("20"),
        commission_round_turn=Decimal("3.10"),
    ),
    "M2K": FuturesContract(
        symbol="M2K",
        description="Micro E-mini Russell 2000",
        exchange="CME",
        currency="USD",
        tick_size=Decimal("0.10"),
        dollars_per_point=Decimal("5"),
        commission_round_turn=Decimal("1.52"),
    ),
    "MYM": FuturesContract(
        symbol="MYM",
        description="Micro E-mini Dow",
        exchange="CBOT",
        currency="USD",
        tick_size=Decimal("1"),
        dollars_per_point=Decimal("0.5"),
        commission_round_turn=Decimal("1.52"),
    ),
    "MGC": FuturesContract(
        symbol="MGC",
        description="Micro Gold",
        exchange="COMEX",
        currency="USD",
        tick_size=Decimal("0.10"),
        dollars_per_point=Decimal("10"),
        commission_round_turn=Decimal("1.52"),
    ),
    "MCL": FuturesContract(
        symbol="MCL",
        description="Micro WTI Crude Oil",
        exchange="NYMEX",
        currency="USD",
        tick_size=Decimal("0.01"),
        dollars_per_point=Decimal("100"),
        commission_round_turn=Decimal("1.52"),
    ),
    "MNG": FuturesContract(
        symbol="MNG",
        description="Micro Henry Hub Natural Gas",
        exchange="NYMEX",
        currency="USD",
        tick_size=Decimal("0.001"),
        dollars_per_point=Decimal("1000"),
        commission_round_turn=Decimal("1.52"),
    ),
    "SIL": FuturesContract(
        symbol="SIL",
        description="1000-oz Silver",
        exchange="COMEX",
        currency="USD",
        tick_size=Decimal("0.005"),
        dollars_per_point=Decimal("1000"),
        commission_round_turn=Decimal("1.52"),
    ),
    "MHG": FuturesContract(
        symbol="MHG",
        description="Micro Copper",
        exchange="COMEX",
        currency="USD",
        tick_size=Decimal("0.0005"),
        dollars_per_point=Decimal("2500"),
        commission_round_turn=Decimal("1.52"),
    ),
}


def get_contract(symbol: str) -> FuturesContract:
    try:
        return CONTRACTS[symbol.strip().upper()]
    except KeyError as exc:
        raise ValueError(f"unsupported contract symbol: {symbol!r}") from exc
