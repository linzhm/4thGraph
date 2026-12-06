"""Check the ColorRoot output projection and archived covenant bytes."""

from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import unittest

from fourthgraph.bsv.pushtx import PUBLIC
from fourthgraph.bsv.transaction import Outpoint, Output

from projects.colorroot.protocol.token import (
    BatchSettlementPolicy, SettlementPolicy, open_token, script_code, token_output,
)


class TokenTests(unittest.TestCase):
    def setUp(self):
        self.anchor = Outpoint(b"\xaa" * 32, 5)
        self.rule_id = b"\xbb" * 32
        lock_hash = b"\xcc" * 32
        self.legacy = SettlementPolicy(self.anchor, self.rule_id, lock_hash)
        self.batch = BatchSettlementPolicy(self.anchor, self.rule_id, b"\xdd" * 32, lock_hash)

    def test_projects_actual_output_value_and_approved_asset(self):
        for policy in (self.legacy, self.batch):
            with self.subTest(policy=type(policy).__name__):
                output = token_output(policy, PUBLIC, 4_000)
                token = open_token(output, policy)
                self.assertEqual(token.asset_id, policy.identity())
                self.assertEqual((token.units, token.carrier_sats, token.holder), (4_000, 4_000, PUBLIC))
                self.assertEqual((token.anchor, token.rule_id), (self.anchor, self.rule_id))
                self.assertIsNone(token.frozen)
                changed_value = open_token(replace(output, value=6_000), policy)
                self.assertEqual(changed_value.asset_id, token.asset_id)
                self.assertEqual((changed_value.units, changed_value.carrier_sats), (6_000, 6_000))

    def test_exact_lock_and_amount(self):
        output = token_output(self.batch, PUBLIC, 4_000)
        self.assertIsNone(open_token(Output(4_000, b"\x51"), self.batch))
        for modified in (replace(self.batch, anchor=Outpoint(b"\x11" * 32, 5)),
                         replace(self.batch, verifier_funding_txid=b"\x22" * 32)):
            with self.assertRaisesRegex(ValueError, "approved settlement policy"):
                open_token(output, modified)
        with self.assertRaisesRegex(ValueError, "approved settlement policy"):
            open_token(replace(output, script=output.script + b"\x51"), self.batch)
        for invalid in (0, -1, 10_001, True):
            with self.assertRaisesRegex(ValueError, "approved range"):
                open_token(replace(output, value=invalid), self.batch)

    def test_archived_compiled_script_digests(self):
        versions = Path(__file__).resolve().parents[1] / "versions"
        for version, batched in (("v0.1.1", False), ("v0.1.3", True), ("v0.1.4", True)):
            with self.subTest(version=version):
                profile = json.loads((versions / version / "settlement-profile.json").read_bytes())
                digest = sha256(script_code(batched=batched)).hexdigest()
                self.assertEqual(digest, profile["token_script_code_sha256"])


if __name__ == "__main__":
    unittest.main()
