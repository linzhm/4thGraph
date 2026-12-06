"""Check fee rounding and funding assignments for a fresh managed profile."""

from hashlib import sha256
import json
import unittest

from testnet_fee_budget import build_budget, sampled_fee_floor


class FundingBudgetTests(unittest.TestCase):
    def test_sampled_mining_floor_covers_all_fixture_transactions(self):
        profile = {"id": "demo-70-issued-proof-managed-p2pkh-budget-v1", "approval": "test-only",
                   "previous_satoshis": 3000, "proof_funding_satoshis": 200000}
        settled = {"first-payment": 289310, "freeze-carol": 287876,
                   "unfreeze-carol": 287875, "restored-holder-transfer": 287907}
        sizes = {"setup": 475, "issuance-anchor": 744, "genesis-right": 1481, "authorized-mint": 2299,
                 **{f"proof-funding-{index + 1}": 283115 for index in range(4)}, **settled}
        rows = {name: {"bytes": size, "fee_satoshis": 200100 if name in settled else 1_000}
                for name, size in sizes.items()}
        report = {"chain_inclusion": "isolated-regtest-confirmed", "profile": profile,
                  "profile_sha256": sha256(json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
                  "operator_operations": {name: f"{name}.json" for name in settled}, "node": {"transactions": rows}}
        preflight = {"network": "testnet", "evidence": "local-node-rpc",
                     "node_policy": {"fees": {"relay_satoshis_per_kb": 500, "mempool_min_satoshis_per_kb": 800,
                                              "mining_satoshis_per_kb": 1001}}}

        self.assertEqual(sampled_fee_floor(preflight), 1001)
        self.assertEqual(build_budget(report, 1001, 12),
                         {"setup_fee_satoshis": 488, "issuance_anchor_funding_fee_satoshis": 757,
                          "issuance_right_satoshis": 5314, "issuance_anchor_satoshis": 6809,
                          "companion_funding_fee_satoshis": 283411, "companion_satoshis": 289512})
        rows["unfreeze-carol"]["fee_satoshis"] = 200099
        with self.assertRaisesRegex(ValueError, "fixed companion value and token fee"):
            build_budget(report, 1001, 12)


if __name__ == "__main__":
    unittest.main()
