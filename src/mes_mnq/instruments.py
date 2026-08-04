"""Research universes and their read-only IBKR price-contract mappings."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable

from .contracts import get_contract


GRINDER_SYMBOLS = ("MES", "MNQ", "M2K", "MYM", "MGC")
COMMODITY_ORB_SYMBOLS = ("MCL", "MNG", "SIL", "MHG", "MGC")
DEFAULT_SYMBOLS = ("MES", "MNQ")


@dataclass(frozen=True)
class HistoricalInstrument:
    """A research symbol plus the IBKR contract used only as its price source."""

    symbol: str
    ibkr_symbol: str
    exchange: str
    data_multiplier: Decimal
    contract_months: tuple[int, ...]
    raw_use_rth: bool
    trading_class: str | None = None

    @property
    def uses_price_proxy(self) -> bool:
        return self.symbol != self.ibkr_symbol


_QUARTERLY = (3, 6, 9, 12)
_METALS = (3, 5, 7, 9, 12)


INSTRUMENTS: dict[str, HistoricalInstrument] = {
    "MES": HistoricalInstrument("MES", "MES", "CME", Decimal("5"), _QUARTERLY, True),
    "MNQ": HistoricalInstrument("MNQ", "MNQ", "CME", Decimal("2"), _QUARTERLY, True),
    "M2K": HistoricalInstrument("M2K", "M2K", "CME", Decimal("5"), _QUARTERLY, True),
    "MYM": HistoricalInstrument("MYM", "MYM", "CBOT", Decimal("0.5"), _QUARTERLY, True),
    "MGC": HistoricalInstrument(
        "MGC", "MGC", "COMEX", Decimal("10"), (2, 4, 6, 8, 10, 12), False
    ),
    "MCL": HistoricalInstrument(
        "MCL", "MCL", "NYMEX", Decimal("100"), tuple(range(1, 13)), False
    ),
    # IBKR can reject the thin micro definitions. Full-size prices are used as an
    # explicit proxy while P&L and risk retain the micro contract economics.
    "MNG": HistoricalInstrument(
        "MNG", "NG", "NYMEX", Decimal("10000"), tuple(range(1, 13)), False
    ),
    "SIL": HistoricalInstrument(
        "SIL", "SI", "COMEX", Decimal("5000"), _METALS, False, "SI"
    ),
    "MHG": HistoricalInstrument(
        "MHG", "HG", "COMEX", Decimal("25000"), _METALS, False, "HG"
    ),
}


def instrument_for(symbol: str) -> HistoricalInstrument:
    normalized = symbol.strip().upper()
    try:
        instrument = INSTRUMENTS[normalized]
    except KeyError as exc:
        raise ValueError(f"unsupported historical research symbol: {symbol!r}") from exc
    get_contract(normalized)
    return instrument


def normalize_symbols(symbols: str | Iterable[str] | None) -> tuple[str, ...]:
    if symbols is None:
        return DEFAULT_SYMBOLS
    values = symbols.split(",") if isinstance(symbols, str) else list(symbols)
    normalized: list[str] = []
    for value in values:
        symbol = str(value).strip().upper()
        if not symbol:
            continue
        instrument_for(symbol)
        if symbol not in normalized:
            normalized.append(symbol)
    if not normalized:
        raise ValueError("at least one supported research symbol is required")
    return tuple(normalized)


__all__ = [
    "COMMODITY_ORB_SYMBOLS",
    "DEFAULT_SYMBOLS",
    "GRINDER_SYMBOLS",
    "HistoricalInstrument",
    "INSTRUMENTS",
    "instrument_for",
    "normalize_symbols",
]
