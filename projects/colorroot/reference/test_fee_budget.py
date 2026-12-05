"""Fee sponsorship and carrier refund vectors for the ColorRoot profile."""

import unittest

from fourthgraph.bsv.transaction import MAX_MONEY

from fee_budget import check_fee_budget, plan_fee_budget


class FeeBudgetTest(unittest.TestCase):
    def test_transfer_split_and_merge_keep_separate_satoshi_roles(self):
        for inputs, outputs, expected_change, expected_topup, expected_refund in (
            ((1_000,), (1_000,), 49_000, 0, 0),
            ((1_000,), (1_000, 1_000), 48_000, 1_000, 0),
            ((1_000, 1_000), (1_000,), 49_000, 0, 1_000),
        ):
            with self.subTest(inputs=inputs, outputs=outputs):
                budget = plan_fee_budget(inputs, outputs, 50_000, fee_sats=1_000)
                self.assertEqual(budget.sponsor_change_sats, expected_change)
                self.assertEqual(budget.carrier_topup_sats, expected_topup)
                self.assertEqual(budget.carrier_refund_sats, expected_refund)
                self.assertEqual(budget, check_fee_budget(
                    inputs, outputs, 50_000, sponsor_change_sats=expected_change,
                    carrier_refund_sats=expected_refund, expected_fee_sats=1_000,
                ))

    def test_zero_change_when_sponsor_funds_exactly(self):
        budget = plan_fee_budget((1_000,), (1_000, 1_000), 2_000, fee_sats=1_000)
        self.assertEqual(budget.sponsor_change_sats, 0)
        self.assertEqual(budget, check_fee_budget(
            (1_000,), (1_000, 1_000), 2_000, sponsor_change_sats=0, carrier_refund_sats=0,
        ))

    def test_auxiliary_funding_is_accounted_for_separately(self):
        amounts = dict(auxiliary_input_sats=(2_000,), auxiliary_output_sats=(2_500,))
        budget = plan_fee_budget((1_000,), (1_000,), 50_000, fee_sats=1_000, **amounts)
        self.assertEqual(budget.auxiliary_net_sats, 500)
        self.assertEqual(budget.sponsor_change_sats, 48_500)
        self.assertEqual(budget, check_fee_budget(
            (1_000,), (1_000,), 50_000, sponsor_change_sats=48_500,
            carrier_refund_sats=0, expected_fee_sats=1_000, **amounts,
        ))
        with self.assertRaisesRegex(ValueError, "auxiliary satoshis"):
            plan_fee_budget((1_000,), (1_000,), 50_000, fee_sats=1_000,
                            auxiliary_input_sats=(2_000,), auxiliary_output_sats=(1_500,))

    def test_merge_refund_cannot_be_absorbed_by_fee_or_sponsor_change(self):
        for change, refund in ((49_000, 0), (50_000, 0), (49_000, 999), (48_999, 1_001)):
            with self.subTest(change=change, refund=refund), self.assertRaisesRegex(ValueError, "carrier refund"):
                check_fee_budget((1_000, 1_000), (1_000,), 50_000,
                                 sponsor_change_sats=change, carrier_refund_sats=refund)

    def test_rejects_wrong_fee_wrong_carrier_and_insufficient_funding(self):
        with self.assertRaisesRegex(ValueError, "approved fee"):
            check_fee_budget((1_000,), (1_000,), 50_000, sponsor_change_sats=49_001,
                             carrier_refund_sats=0, expected_fee_sats=1_000)
        with self.assertRaisesRegex(ValueError, "token carrier"):
            plan_fee_budget((1_000,), (999,), 50_000, fee_sats=1_000)
        with self.assertRaisesRegex(ValueError, "cannot cover"):
            plan_fee_budget((1_000,), (1_000, 1_000), 1_999, fee_sats=1_000)
        with self.assertRaisesRegex(ValueError, "positive satoshis"):
            plan_fee_budget((1_000,), (1_000,), 0, fee_sats=0)

    def test_rejects_invalid_values_and_monetary_range(self):
        for value in (-1, True, 1.5, MAX_MONEY + 1):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "invalid satoshi amount"):
                plan_fee_budget((1_000,), (1_000,), 50_000, fee_sats=value)
        with self.assertRaisesRegex(ValueError, "total transaction inputs"):
            plan_fee_budget((1_000,), (1_000,), MAX_MONEY, fee_sats=1_000)
        with self.assertRaisesRegex(ValueError, "miner fee"):
            check_fee_budget((1_000,), (1_000,), 50_000, sponsor_change_sats=50_001,
                             carrier_refund_sats=0)


if __name__ == "__main__":
    unittest.main()
