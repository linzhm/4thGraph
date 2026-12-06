"""Construct one inert managed P2PKH funding preview without a wallet."""

from hashlib import sha256
import json
import unittest

from managed_issuance import p2pkh
from proof_lineage import MANAGED_STATE, POLICY_SCHEMA
from shared.script import asm, push
from shared.transaction import Input, Output, Transaction, hash256, preimage_all
from testnet_desktop import preview_managed_funding


def inert_verifier_funding():
    owner = bytes.fromhex("0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798")
    parent = Transaction((Input(b"\x56" * 32, 0),), (Output(3_000, p2pkh(owner)),))
    verifier = asm("OP_0 OP_RETURN") + push(b"inert verifier destination")
    profile = {"id": "inert-preparation-test", "companion_funding": "signed-p2pkh-v1",
               "proof_funding_satoshis": 1_000}
    policy = {
        "network": "regtest", "schema": POLICY_SCHEMA, "state_encoding": MANAGED_STATE,
        "profile": profile,
        "profile_sha256": sha256(json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
        "verifier_lock_sha256": sha256(verifier).hexdigest(),
    }
    intent = {
        "input": {"transaction": parent.serialize().hex(), "vout": 0},
        "owner": owner.hex(), "destination": "verifier", "fee_satoshis": 2_000, "output_script": verifier.hex(),
    }
    return policy, intent, parent


class ManagedFundingPreviewTests(unittest.TestCase):
    def test_one_inert_unsigned_funding_action_keeps_the_selected_outpoint_and_fee(self):
        policy, intent, parent = inert_verifier_funding()
        report = preview_managed_funding(policy, intent, max_budget=3_000)
        signing = report["signing"]
        candidate = Transaction.parse(bytes.fromhex(signing["unsigned_transaction"]))
        self.assertEqual(candidate.inputs, (Input(parent.txid_wire(), 0),))
        self.assertEqual(candidate.outputs, (Output(1_000, bytes.fromhex(intent["output_script"])),))
        outpoint = f"{parent.txid()}:0"
        digest = hash256(preimage_all(candidate, 0, 3_000, parent.outputs[0].script)).hex()
        self.assertEqual(signing["roles"], [{"vin": 0, "role": "funder", "key": intent["owner"],
                                             "digest": digest, "sighash": "41", "outpoint": outpoint}])
        self.assertEqual((report["network"], report["funding"]["outpoint"], signing["fee_satoshis"]),
                         ("regtest", outpoint, 2_000))
        self.assertIsNone(report["wallet"])
        self.assertIsNone(report["proving"])
        with self.assertRaisesRegex(ValueError, "explicit budget"):
            preview_managed_funding(policy, intent, max_budget=2_999)
        with self.assertRaisesRegex(ValueError, "managed Testnet policy"):
            preview_managed_funding(policy, intent, max_budget=3_000, read=self.fail)


if __name__ == "__main__":
    unittest.main()
