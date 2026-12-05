"""Managed preparation with small pinned templates and no prover dependency."""

from hashlib import sha256
import unittest

from managed_lifecycle import ManagedPrepared, SEPARATOR, VERIFIER_SATS
from merge_operation import MergePrepared
from proof_lineage import ACTIVE_STATE, BURN_DOMAIN, MANAGED_STATE, POLICY_SCHEMA
from shared.pushtx import PUBLIC
from shared.script import asm, push
from shared.transaction import Input, Output, Transaction


MANAGER = b"\x03" + PUBLIC[1:]
CODE = asm("OP_1")


def typed_fixture(*, frozen=False):
    state = PUBLIC + bytes([18 | (0x80 if frozen else 0)])
    token = Transaction((Input(bytes(32), 1),), (Output(2000, push(state) + SEPARATOR + CODE),))
    suffix = push(PUBLIC) + asm("OP_CHECKSIGVERIFY") + push(PUBLIC) + asm("OP_CHECKSIG")
    verifier_lock = CODE + SEPARATOR + suffix
    verifier = Transaction((Input(bytes(32), 2),), (Output(VERIFIER_SATS, verifier_lock),))
    policy = {"schema": POLICY_SCHEMA, "state_encoding": MANAGED_STATE, "network": "regtest",
              "manager_key": MANAGER.hex(), "anchor": "33" * 32 + ":0", "profile_sha256": "44" * 32,
              "token_code_sha256": sha256(CODE).hexdigest(), "verifier_lock_sha256": sha256(verifier_lock).hexdigest()}
    intent = {"token": {"transaction": token.serialize().hex(), "vout": 0}, "verifier": verifier.serialize().hex(),
              "recipient": {"owner": MANAGER.hex(), "units": 12}}
    return policy, intent


class ManagedPreparationTests(unittest.TestCase):
    def test_active_only_profile_uses_holder_and_disables_management(self):
        policy, intent = typed_fixture()
        config = dict(policy, state_encoding=ACTIVE_STATE, issuance_right_count=2)
        with self.assertRaisesRegex(ValueError, "management is disabled"):
            ManagedPrepared.build(config, "freeze", intent)
        prepared = ManagedPrepared.build(config, "transfer", intent)
        self.assertEqual(prepared.signer_request()["roles"][0]["role"], "holder")
        self.assertEqual(prepared.transaction.outputs[1].script[34], 6)

    def test_manager_prepares_only_a_state_flip_of_the_selected_output(self):
        for name, frozen in (("freeze", False), ("unfreeze", True)):
            with self.subTest(name=name):
                policy, intent = typed_fixture(frozen=frozen)
                plan = ManagedPrepared.build(policy, name, intent)
                expected = push(PUBLIC + bytes([18 | (0x80 if not frozen else 0)])) + SEPARATOR + CODE
                self.assertEqual(plan.transaction.outputs, (Output(1900, expected),))
                signer, sponsor = plan.signer_request()["roles"]
                self.assertEqual((signer["vin"], signer["role"], signer["key"]), (0, "manager", MANAGER.hex()))
                self.assertEqual((sponsor["vin"], sponsor["role"], sponsor["key"]), (1, "sponsor", PUBLIC.hex()))
                with self.assertRaisesRegex(ValueError, "current state"):
                    ManagedPrepared.build(policy, "freeze" if frozen else "unfreeze", intent)

    def test_holder_cannot_prepare_payment_from_a_frozen_output(self):
        policy, intent = typed_fixture(frozen=True)
        with self.assertRaisesRegex(ValueError, "frozen token"):
            ManagedPrepared.build(policy, "transfer", intent)
        policy, intent = typed_fixture()
        plan = ManagedPrepared.build(policy, "transfer", intent)
        self.assertEqual([output.value for output in plan.transaction.outputs], [700, 1200])
        self.assertEqual(plan.signer_request()["roles"][0]["role"], "holder")
        with self.assertRaisesRegex(ValueError, "public signals"):
            plan.assemble(policy, {}, {}, ["0"] * 4, {})

    def test_partial_and_full_burn_preserve_the_holder_and_bind_the_record(self):
        policy, intent = typed_fixture()
        for amount in (9, 18):
            with self.subTest(amount=amount):
                plan = ManagedPrepared.build(policy, "burn", {**intent, "burn": {"units": amount}})
                remaining = 18 - amount
                refund = push(PUBLIC + bytes([remaining])) + SEPARATOR + CODE if remaining else (
                    push(PUBLIC) + asm("OP_CHECKSIG"))
                record = asm("OP_0 OP_RETURN") + push(BURN_DOMAIN + bytes.fromhex(policy["profile_sha256"]) + bytes([amount]))
                self.assertEqual(plan.transaction.outputs, (Output(1900, refund), Output(0, record)))
                self.assertEqual(plan.signer_request()["roles"][0]["key"], PUBLIC.hex())
        with self.assertRaisesRegex(ValueError, "exact burn unit"):
            ManagedPrepared.build(policy, "burn", {**intent, "burn": {"units": 9, "recipient": MANAGER.hex()}})
        frozen_policy, frozen_intent = typed_fixture(frozen=True)
        with self.assertRaisesRegex(ValueError, "frozen token"):
            ManagedPrepared.build(frozen_policy, "burn", {**frozen_intent, "burn": {"units": 9}})

    def test_merge_supports_exact_payment_and_first_holder_change(self):
        policy, intent = typed_fixture()
        policy.update(state_encoding=ACTIVE_STATE, issuance_right_count=2,
                      merge_verifier_lock_sha256=policy["verifier_lock_sha256"])
        inputs = []
        for index, (owner, units) in enumerate(((PUBLIC, 18), (MANAGER, 27))):
            script = push(owner + bytes([units])) + SEPARATOR + CODE
            payment = Transaction((Input(bytes(32), index), Input(b"\x01" * 32, index)), (Output(2000, script),))
            inputs.append({"transaction": payment.serialize().hex(), "vout": 0})
        request = {"inputs": inputs, "verifier": intent["verifier"], "recipient": {"owner": MANAGER.hex(), "units": 40}}
        change = MergePrepared.build(policy, "merge", request)
        self.assertEqual([(row["owner"], row["units"], row["satoshis"]) for row in change.signer_request()["outputs"]],
                         [(MANAGER.hex(), 40, 2300), (PUBLIC.hex(), 5, 1200)])
        exact = MergePrepared.build(policy, "merge", {**request, "recipient": {"owner": MANAGER.hex(), "units": 45}})
        self.assertEqual([(row["units"], row["satoshis"]) for row in exact.signer_request()["outputs"]], [(45, 3500)])
        with self.assertRaisesRegex(ValueError, "distinct holder and verifier outpoints"):
            MergePrepared.build(policy, "merge", {**request, "inputs": [inputs[0], inputs[0]]})
