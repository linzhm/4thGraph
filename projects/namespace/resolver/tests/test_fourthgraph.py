"""Focused transaction binding cases using a synthetic parent."""

from copy import deepcopy
from hashlib import sha256
import os
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from yns_fourthgraph import FOURTHGRAPH_REVISION, assemble, build, replay, validate_inputs


def parent_hex(first_script="51"):
    first = bytes.fromhex(first_script)
    return (
        "0200000001" + "00" * 32 + "ffffffff020101ffffffff02"
        + "4c04000000000000" + bytes([len(first)]).hex() + first_script
        + "c800000000000000015100000000"
    )


@unittest.skipUnless(os.environ.get("YNS_4THGRAPH_CHECKOUT"), "set YNS_4THGRAPH_CHECKOUT")
class FourthGraphWireTests(unittest.TestCase):
    def setUp(self):
        self.checkout = os.environ["YNS_4THGRAPH_CHECKOUT"]
        self.spec = {
            "version": 2,
            "locktime": 42,
            "inputs": [
                {"previous_transaction_hex": parent_hex(), "vout": 0, "sequence": 0xFFFFFFFE},
                {"previous_transaction_hex": parent_hex(), "vout": 1},
            ],
            "outputs": [{"satoshis": 900, "script_hex": "51"}],
            "change": {"fee_satoshis": 10, "script_hex": "52"},
        }

    def test_construct_and_replay_exact_order_value_and_external_unlocks(self):
        report = build(self.spec, self.checkout)
        self.assertEqual(report["fourthgraph_revision"], FOURTHGRAPH_REVISION)
        self.assertEqual(report["fee_satoshis"], 10)
        parent = sha256(sha256(bytes.fromhex(parent_hex())).digest()).digest()
        expected = (
            "0200000002" + parent.hex() + "0000000000feffffff"
            + parent.hex() + "0100000000ffffffff02"
            + "84030000000000000151860100000000000001522a000000"
        )
        self.assertEqual(report["unsigned_transaction_hex"], expected)
        self.assertEqual(
            [row["prevout"] for row in report["signing_requests"]],
            [f"{parent[::-1].hex()}:0", f"{parent[::-1].hex()}:1"],
        )
        self.assertEqual(
            [row["previous_output_satoshis"] for row in report["signing_requests"]], [1100, 200]
        )
        self.assertTrue(all(row["sighash"] == 0x41 for row in report["signing_requests"]))
        immutable = assemble(self.spec, ["51", ""], self.checkout)
        self.assertNotEqual(immutable["txid"], report["unsigned_txid"])
        self.assertEqual(replay(self.spec, immutable["transaction_hex"], self.checkout), immutable)
        altered = deepcopy(self.spec)
        altered["outputs"][0]["satoshis"] = 899
        with self.assertRaisesRegex(ValueError, "changes the authorized candidate"):
            replay(altered, immutable["transaction_hex"], self.checkout)

    def test_wrong_parent_cannot_replay_a_real_candidate(self):
        raw = assemble(self.spec, ["51", ""], self.checkout)["transaction_hex"]
        altered = deepcopy(self.spec)
        altered["inputs"][0]["previous_transaction_hex"] = parent_hex("52")
        with self.assertRaisesRegex(ValueError, "changes the authorized candidate"):
            replay(altered, raw, self.checkout)

    def test_reject_duplicate_outpoints_invalid_locktime_and_bad_amounts(self):
        duplicate = deepcopy(self.spec)
        duplicate["inputs"][1]["vout"] = 0
        inactive = deepcopy(self.spec)
        inactive["inputs"][0].pop("sequence")
        excess = deepcopy(self.spec)
        excess["change"]["fee_satoshis"] = 500
        for spec, error in (
            (duplicate, "duplicate input"),
            (inactive, "non-final input"),
            (excess, "fee_satoshis"),
        ):
            with self.subTest(error=error):
                with self.assertRaisesRegex(ValueError, error):
                    build(spec, self.checkout)

    def test_nonzero_locktime_changes_every_signing_digest(self):
        first = build(self.spec, self.checkout)["signing_requests"]
        changed = deepcopy(self.spec)
        changed["locktime"] += 1
        second = build(changed, self.checkout)["signing_requests"]
        for before, after in zip(first, second, strict=True):
            self.assertNotEqual(before["digest_hex"], after["digest_hex"])

    def test_codeseparator_anchor_requires_explicit_path(self):
        altered = deepcopy(self.spec)
        for item in altered["inputs"]:
            item["previous_transaction_hex"] = parent_hex("ab51")
        with self.assertRaisesRegex(ValueError, "selected script_code_offset"):
            build(altered, self.checkout)
        altered["inputs"][0]["script_code_offset"] = 1
        self.assertEqual(
            build(altered, self.checkout)["signing_requests"][0]["script_code_hex"], "51"
        )

    @unittest.skipUnless(os.environ.get("YNS_TEST_CHAIN_GANG"), "set YNS_TEST_CHAIN_GANG for pinned chain-gang")
    def test_pinned_engine_accepts_and_rejects_real_input_scripts(self):
        context = {
            "utxo_heights": [1000000, 1000000],
            "spend_height": 1000100,
            "activation_height": 943816,
        }
        for script, verdict in (("51", "accepted"), ("00", "rejected")):
            with self.subTest(verdict=verdict):
                plan = deepcopy(self.spec)
                for item in plan["inputs"]:
                    item["previous_transaction_hex"] = parent_hex(script)
                raw = assemble(plan, ["", ""], self.checkout)["transaction_hex"]
                receipt = validate_inputs(plan, raw, context, self.checkout)["input_validation"]
                self.assertEqual(receipt["status"], verdict, receipt)
