import unittest
from decimal import Decimal

import _bootstrap  # noqa: F401
from mes_mnq.topstep_rules import (
    combine_target,
    evaluate_consistency,
    standard_xfa_winning_days,
)


class TopstepRuleTests(unittest.TestCase):
    def test_combine_consistency_at_limit(self) -> None:
        result = evaluate_consistency([1500, 1000, 500], limit="0.50", minimum_days=2)
        self.assertTrue(result.eligible)
        self.assertEqual(result.ratio, Decimal("0.5"))

    def test_combine_consistency_over_limit(self) -> None:
        result = evaluate_consistency([1600, 1000, 400], limit="0.50", minimum_days=2)
        self.assertFalse(result.eligible)
        self.assertEqual(result.required_total_profit, Decimal("3200"))

    def test_xfa_consistency_requires_three_days(self) -> None:
        two_days = evaluate_consistency([400, 600], limit="0.40", minimum_days=3)
        three_days = evaluate_consistency([400, 300, 300], limit="0.40", minimum_days=3)
        self.assertFalse(two_days.eligible)
        self.assertTrue(three_days.eligible)

    def test_non_positive_profit_is_not_eligible(self) -> None:
        result = evaluate_consistency([100, -200], limit="0.50")
        self.assertFalse(result.eligible)
        self.assertIsNone(result.ratio)

    def test_implied_combine_target(self) -> None:
        self.assertEqual(combine_target(1800, 3000), Decimal("3600"))
        self.assertEqual(combine_target(1200, 3000), Decimal("3000"))

    def test_standard_xfa_winning_day_count(self) -> None:
        self.assertEqual(standard_xfa_winning_days([150, 149.99, 200, -20, 151]), 3)


if __name__ == "__main__":
    unittest.main()

