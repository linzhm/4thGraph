"""Check the managed guest input format with inert, unsigned data."""

from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from unittest import TestCase

from demo70_token import MANAGED_STATE, successor_script
from managed_receipt_material import identify_managed_renewal
from proof_lineage import MAX_UINT32, POLICY_SCHEMA
from receipt_preparation import ReceiptTarget
from recursive_receipt import APPROVAL_SCHEMA, digest
from shared.script import push
from shared.transaction import Input, Output, Transaction, hash256, preimage_all


KEY = bytes.fromhex("0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798")
CODE = b"\x51"
PROFILE = {"approval": "test-only"}
POLICY = {
    "schema": POLICY_SCHEMA, "network": "regtest", "profile": PROFILE, "profile_sha256": digest(PROFILE),
    "state_encoding": MANAGED_STATE, "anchor": "11" * 32 + ":0",
    "token_code_sha256": sha256(CODE).hexdigest(), "verifier_lock_sha256": sha256(b"\x52").hexdigest(),
}
GUEST = {
    "profile_sha256": list(bytes.fromhex(POLICY["profile_sha256"])), "anchor": {"txid_wire": [17] * 32, "vout": 0},
    "right_output_sha256": [2] * 32, "mint_output_sha256": [3] * 32,
    "token_code_sha256": list(bytes.fromhex(POLICY["token_code_sha256"])),
    "verifier_lock_sha256": list(bytes.fromhex(POLICY["verifier_lock_sha256"])),
    "verifier_satoshis": 1000, "verifier_script_code": [0x53],
}
POLICY_SHA = sha256(
    b"4thGraph/demo70/lineage-policy/v1\0"
    + bytes.fromhex(POLICY["profile_sha256"]) + b"\x11" * 32 + bytes(4)
    + b"\x02" * 32 + b"\x03" * 32 + sha256(CODE).digest() + sha256(b"\x52").digest()
    + (1000).to_bytes(8, "little") + sha256(b"\x53").digest()
).hexdigest()
APPROVAL = {
    "schema": APPROVAL_SCHEMA, "deployment_sha256": digest(POLICY), "lineage_policy_sha256": POLICY_SHA,
    "image_id": "33" * 32, "verifier_sha256": "44" * 32,
}
PARENT = b"\x55" * 32
PARENT_OUTPOINT = f"{PARENT.hex()}:3"


def example(action=KEY + b"\x06"):
    witness = push(b"inert") + push(bytes.fromhex(POLICY["profile_sha256"])) + push(action)
    return Transaction(
        (Input(PARENT, 3, witness), Input(b"\x66" * 32, 0)),
        (Output(700, successor_script(CODE, KEY, 6)), Output(1200, successor_script(CODE, KEY, 12))),
    )


def record_for(tx, vout=1):
    receipt = {"policy": POLICY, "requests": [{"transaction_hex": tx.serialize().hex()}]}
    target = ReceiptTarget(Path("unused.sqlite"), f"{tx.txid()}:{vout}", digest(POLICY),
                           sha256(tx.outputs[vout].serialize()).hexdigest())
    return target, receipt


class ManagedReceiptMaterialTests(TestCase):
    def test_exact_change_and_parent_produce_guest_input_tuple(self):
        tx = example()
        target, record = record_for(tx)
        identified = identify_managed_renewal(target, record, approval=APPROVAL, guest_policy=GUEST)
        self.assertEqual(identified.predecessor_outpoint, PARENT_OUTPOINT)
        material = identified.with_predecessor(PARENT_OUTPOINT, b"opaque receipt fixture", 2)
        self.assertEqual(material.transaction, tx.serialize())
        self.assertEqual(material.image_id, APPROVAL["image_id"])
        self.assertEqual(material.verifier_sha256, APPROVAL["verifier_sha256"])
        self.assertEqual(json.loads(material.guest_policy_json), GUEST)
        self.assertEqual(material.predecessor_receipt, b"opaque receipt fixture")
        expected = json.loads(material.expectation_json)
        self.assertEqual(bytes(expected["policy_sha256"]).hex(), POLICY_SHA)
        self.assertEqual(expected["transfer_count"], 3)
        self.assertEqual(expected["coin"], {
            "outpoint": {"txid_wire": list(tx.txid_wire()), "vout": 1},
            "output_sha256": list(bytes.fromhex(target.output_sha256)),
            "owner": list(KEY), "units": 12, "frozen": False, "satoshis": 1200,
        })
        self.assertEqual(expected["token_input"], {"txid_wire": list(PARENT), "vout": 3})
        self.assertEqual(bytes(expected["verifier_forkid_all"]), hash256(preimage_all(tx, 1, 1000, b"\x53")))

    def test_outpoint_and_output_digest_are_exact(self):
        target, record = record_for(example())
        with self.assertRaisesRegex(ValueError, "differs from the accepted outpoint"):
            identify_managed_renewal(replace(target, outpoint="77" * 32 + ":1"), record,
                                     approval=APPROVAL, guest_policy=GUEST)
        with self.assertRaisesRegex(ValueError, "differs from the accepted output digest"):
            identify_managed_renewal(replace(target, output_sha256="77" * 32), record,
                                     approval=APPROVAL, guest_policy=GUEST)

    def test_guest_and_deployment_pins_are_independent(self):
        target, record = record_for(example())
        with self.assertRaisesRegex(ValueError, "guest policy differs"):
            identify_managed_renewal(target, record, approval=APPROVAL,
                                     guest_policy={**GUEST, "verifier_satoshis": 1001})
        with self.assertRaisesRegex(ValueError, "outside the approved managed deployment"):
            identify_managed_renewal(replace(target, deployment_sha256="77" * 32), record,
                                     approval=APPROVAL, guest_policy=GUEST)

    def test_unavailable_or_mismatched_predecessor_cannot_finish_inputs(self):
        target, record = record_for(example())
        identified = identify_managed_renewal(target, record, approval=APPROVAL, guest_policy=GUEST)
        with self.assertRaisesRegex(ValueError, "different token input"):
            identified.with_predecessor("55" * 32 + ":0", b"inert", 2)
        with self.assertRaisesRegex(ValueError, "invalid managed predecessor"):
            identified.with_predecessor(PARENT_OUTPOINT, b"", 2)
        with self.assertRaisesRegex(ValueError, "expected an integer"):
            identified.with_predecessor(PARENT_OUTPOINT, b"inert", MAX_UINT32)

    def test_nontransfer_action_and_missing_wire_cannot_enter_this_recipe(self):
        for action in (b"UF", KEY + b"\x07"):
            with self.subTest(action=action):
                target, record = record_for(example(action))
                with self.assertRaisesRegex(ValueError, "ordinary transfer only"):
                    identify_managed_renewal(target, record, approval=APPROVAL, guest_policy=GUEST)
        target, _ = record_for(example())
        with self.assertRaisesRegex(ValueError, "missing committed transaction wire"):
            identify_managed_renewal(target, {"policy": POLICY}, approval=APPROVAL, guest_policy=GUEST)
