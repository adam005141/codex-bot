import unittest

import _bootstrap  # noqa: F401
from mes_mnq.ibkr_api_inventory import SYMBOLS, qualification, sanitize_text


def successful_result() -> dict:
    return {
        "handshake": {"completed": True},
        "contracts": {symbol: [{"symbol": symbol}] for symbol in SYMBOLS},
        "errors": [{"code": 2104, "message": "market data farm is OK"}],
    }


class InventoryTests(unittest.TestCase):
    def test_account_like_tokens_are_redacted(self) -> None:
        self.assertNotIn("DU1234567", sanitize_text("account DU1234567 rejected"))
        self.assertIn("[REDACTED_ACCOUNT]", sanitize_text("account DU1234567 rejected"))

    def test_complete_inventory_qualifies(self) -> None:
        qualified, reasons = qualification(successful_result())
        self.assertTrue(qualified)
        self.assertEqual(reasons, [])

    def test_missing_symbol_fails(self) -> None:
        result = successful_result()
        result["contracts"]["MNQ"] = []
        qualified, reasons = qualification(result)
        self.assertFalse(qualified)
        self.assertIn("no contract details returned for MNQ", reasons)

    def test_non_informational_error_fails(self) -> None:
        result = successful_result()
        result["errors"].append({"code": 200, "message": "no security definition"})
        qualified, reasons = qualification(result)
        self.assertFalse(qualified)
        self.assertIn("one or more non-informational API errors occurred", reasons)


if __name__ == "__main__":
    unittest.main()

