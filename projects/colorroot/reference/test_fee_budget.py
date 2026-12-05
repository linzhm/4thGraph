"""Colored satoshi and ordinary fee sponsorship vectors for ColorRoot."""

import unittest

from fourthgraph.bsv.transaction import MAX_MONEY

from fee_budget import check_fee_budget, plan_fee_budget


class FeeBudgetTest(unittest.TestCase):
    def test_transfer_split_and_merge_keep_separate_satoshi_roles(self):
        for inputs, outputs in (
            ((10_000,), (10_000,)),
            ((10_000,), (4_000, 6_000)),
            ((4_000, 6_000), (10_000,)),
        ):
            with self.subTest(inputs=inputs, outputs=outputs):
                budget = plan_fee_budget(inputs, outputs, 50_000, fee_sats=1_000)
                self.assertEqual(budget.sponsor_change_sats, 49_000)
                self.assertEqual(budget, check_fee_budget(
                    inputs, outputs, 50_000, sponsor_change_sats=49_000, expected_fee_sats=1_000,
                ))

    def test_zero_change_when_sponsor_funds_exactly(self):
        budget = plan_fee_budget((10_000,), (4_000, 6_000), 1_000, fee_sats=1_000)
        self.assertEqual(budget.sponsor_change_sats, 0)
        self.assertEqual(budget, check_fee_budget(
            (10_000,), (4_000, 6_000), 1_000, sponsor_change_sats=0,
        ))

    def test_auxiliary_funding_is_accounted_for_separately(self):
        amounts = dict(auxiliary_input_sats=(2_000,), auxiliary_output_sats=(2_500,))
        budget = plan_fee_budget((10_000,), (10_000,), 50_000, fee_sats=1_000, **amounts)
        self.assertEqual(budget.auxiliary_net_sats, 500)
        self.assertEqual(budget.sponsor_change_sats, 48_500)
        self.assertEqual(budget, check_fee_budget(
            (10_000,), (10_000,), 50_000, sponsor_change_sats=48_500, expected_fee_sats=1_000, **amounts,
        ))
        with self.assertRaisesRegex(ValueError, "auxiliary satoshis"):
            plan_fee_budget((10_000,), (10_000,), 50_000, fee_sats=1_000,
                            auxiliary_input_sats=(2_000,), auxiliary_output_sats=(1_500,))

    def test_colored_satoshis_cannot_fund_fee_or_be_added_from_the_sponsor(self):
        for colored_out, change in ((9_999, 49_001), (10_001, 48_999)):
            with self.subTest(colored_out=colored_out), self.assertRaisesRegex(ValueError, "colored input"):
                check_fee_budget((4_000, 6_000), (colored_out,), 50_000,
                                 sponsor_change_sats=change, expected_fee_sats=1_000)

    def test_issuance_is_funded_by_the_anchor_and_sponsor_pays_only_fee(self):
        issuer = dict(issuer_input_sats=20_000, issuer_change_sats=10_000)
        budget = plan_fee_budget((), (10_000,), 50_000, fee_sats=1_000, **issuer)
        self.assertEqual(budget.sponsor_change_sats, 49_000)
        self.assertEqual(budget, check_fee_budget((), (10_000,), 50_000, sponsor_change_sats=49_000,
                                                  expected_fee_sats=1_000, **issuer))
        with self.assertRaisesRegex(ValueError, "issuance anchor must fund"):
            plan_fee_budget((), (10_000,), 50_000, fee_sats=1_000,
                            issuer_input_sats=20_000, issuer_change_sats=10_001)

    def test_rejects_wrong_fee_and_insufficient_funding(self):
        with self.assertRaisesRegex(ValueError, "approved fee"):
            check_fee_budget((10_000,), (10_000,), 50_000, sponsor_change_sats=49_001, expected_fee_sats=1_000)
        with self.assertRaisesRegex(ValueError, "cannot cover"):
            plan_fee_budget((10_000,), (4_000, 6_000), 999, fee_sats=1_000)
        with self.assertRaisesRegex(ValueError, "positive satoshis"):
            plan_fee_budget((10_000,), (10_000,), 0, fee_sats=0)

    def test_rejects_invalid_values_and_monetary_range(self):
        for value in (-1, True, 1.5, MAX_MONEY + 1):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "invalid satoshi amount"):
                plan_fee_budget((10_000,), (10_000,), 50_000, fee_sats=value)
        with self.assertRaisesRegex(ValueError, "total transaction inputs"):
            plan_fee_budget((10_000,), (10_000,), MAX_MONEY, fee_sats=1_000)
        with self.assertRaisesRegex(ValueError, "miner fee"):
            check_fee_budget((10_000,), (10_000,), 50_000, sponsor_change_sats=50_001)


if __name__ == "__main__":
    unittest.main()
