import unittest
from decimal import Decimal

import _bootstrap  # noqa: F401
from mes_mnq.contracts import CONTRACTS, get_contract
from mes_mnq.risk import size_for_risk
from mes_mnq.instruments import (
    COMMODITY_ORB_SYMBOLS,
    GRINDER_SYMBOLS,
    instrument_for,
    normalize_symbols,
)


class ContractTests(unittest.TestCase):
    def test_micro_tick_values(self) -> None:
        self.assertEqual(CONTRACTS["MES"].tick_value, Decimal("1.25"))
        self.assertEqual(CONTRACTS["MNQ"].tick_value, Decimal("0.50"))
        self.assertEqual(CONTRACTS["SIL"].tick_value, Decimal("5.000"))
        self.assertEqual(CONTRACTS["MHG"].tick_value, Decimal("1.2500"))

    def test_symbol_lookup_is_normalized(self) -> None:
        self.assertIs(get_contract(" mes "), CONTRACTS["MES"])

    def test_unknown_symbol_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            get_contract("CL")

    def test_research_universes_are_explicit_and_disjoint_by_job(self) -> None:
        self.assertEqual(GRINDER_SYMBOLS, ("MES", "MNQ", "M2K", "MYM", "MGC"))
        self.assertEqual(COMMODITY_ORB_SYMBOLS, ("MCL", "MNG", "SIL", "MHG", "MGC"))
        self.assertEqual(instrument_for("MNG").ibkr_symbol, "NG")
        self.assertTrue(instrument_for("SIL").uses_price_proxy)
        self.assertEqual(normalize_symbols("mes, MGC,mes"), ("MES", "MGC"))


class RiskTests(unittest.TestCase):
    def test_size_never_exceeds_budget(self) -> None:
        result = size_for_risk("MES", 250, 12)
        self.assertEqual(result.contracts, 4)
        self.assertEqual(result.risk_per_contract, Decimal("60"))
        self.assertEqual(result.total_risk, Decimal("240"))
        self.assertEqual(result.unused_risk, Decimal("10"))

    def test_max_contract_cap_is_applied(self) -> None:
        result = size_for_risk("MNQ", 1000, 10, max_contracts=3)
        self.assertEqual(result.contracts, 3)
        self.assertEqual(result.total_risk, Decimal("60"))

    def test_invalid_inputs_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            size_for_risk("MES", 0, 10)
        with self.assertRaises(ValueError):
            size_for_risk("MES", 100, 0)


if __name__ == "__main__":
    unittest.main()
