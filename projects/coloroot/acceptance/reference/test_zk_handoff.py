"""Exercise the ColorRoot-to-SPV Token boundary with isolated test outputs."""

from dataclasses import replace
from importlib.util import find_spec
from types import SimpleNamespace
import unittest

from fourthgraph.bsv.script import number
from projects.coloroot.protocol.spend import UTXO
from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction

from issuance_intent import build_issuance
from payment_intent import ReceiptProfile, TokenState, TransferPolicy, _owner_lock, build_transfer
from zk_handoff import verify_issuance_handoff, verify_transfer_handoff


ANCHOR = Outpoint(b"a" * 32, 0)
RULE = "fixture-rule"
PROFILE = ReceiptProfile("fixture-receipt", "test-only build", "0" * 64)

HOLDER = bytes.fromhex("0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798")
OTHER_HOLDER = b"\x03" + HOLDER[1:]
HAS_HANDOFF = find_spec("fourthgraph.verification.detached_receipt") is not None


def _recipient(output, parent_vins):
    return SimpleNamespace(profile_id=PROFILE.profile_id, verifier_build=PROFILE.verifier_build,
                           verification_key_sha256=PROFILE.verification_key_sha256, output=output,
                           parent_vins=parent_vins)


def _parent(marker, output):
    return UTXO(Transaction((Input(marker * 32, 0),), (output,)), 0)


class HandoffTests(unittest.TestCase):
    def setUp(self):
        # Exact fixture-only code table exercises the SDK while the new CR lock
        # is pending. None of these synthetic locks supplies zk proof evidence.
        locks = {
            number(1): TokenState(ANCHOR, RULE, HOLDER),
            number(2): TokenState(ANCHOR, RULE, OTHER_HOLDER),
        }
        local = TransferPolicy(ANCHOR, RULE, locks.get, PROFILE)
        sponsor = _parent(b"s", Output(50_000, _owner_lock(HOLDER)))
        token = _parent(b"t", Output(10_000, number(1)))
        self.intent = build_transfer((sponsor, token), (Output(4_000, number(2)), Output(6_000, number(1))),
                                     policy=local, fee_sats=1_000)
        self.final = self.intent.tx.with_script(0, number(4)).with_script(1, number(5))
        self.outpoint = Outpoint(self.final.txid_wire(), 0)
        self.local = _recipient(self.outpoint, (1,))

    def test_requires_locally_approved_profile(self):
        with self.assertRaisesRegex(ValueError, "no approved"):
            verify_transfer_handoff("receiver", replace(self.intent, receipt_profile=None), self.final,
                                    self.local, None)
        wrong = _recipient(self.outpoint, (1,))
        wrong.profile_id = "alternate"
        with self.assertRaisesRegex(ValueError, "differs from the approved"):
            verify_transfer_handoff("receiver", self.intent, self.final, wrong, None)

    def test_rejects_unapproved_verifier_identity(self):
        for field, value in (("verifier_build", "different build"), ("verification_key_sha256", "f" * 64)):
            wrong = _recipient(self.outpoint, (1,))
            setattr(wrong, field, value)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "build or VK"):
                verify_transfer_handoff("receiver", self.intent, self.final, wrong, None)

    def test_fee_input_cannot_be_selected_as_provenance_parent(self):
        wrong = _recipient(self.outpoint, (0,))
        with self.assertRaisesRegex(ValueError, "every actual token input"):
            verify_transfer_handoff("receiver", self.intent, self.final, wrong, None)

    def test_sponsor_change_is_not_a_receipt_target(self):
        wrong = _recipient(Outpoint(self.final.txid_wire(), self.intent.sponsor_change_vout), (1,))
        with self.assertRaisesRegex(ValueError, "not an approved ColorRoot"):
            verify_transfer_handoff("receiver", self.intent, self.final, wrong, None)

    def test_only_the_frozen_body_can_receive_finalized_receipts(self):
        payment, change, sponsor_change = self.final.outputs
        for outputs in (self.final.outputs[::-1],
                        (replace(payment, value=4_001), replace(change, value=5_999), sponsor_change)):
            changed = replace(self.final, outputs=outputs)
            with self.subTest(outputs=outputs), self.assertRaisesRegex(ValueError, "differs from the audited"):
                verify_transfer_handoff("receiver", self.intent, changed, self.local, None)
        with self.assertRaisesRegex(ValueError, "complete all settlement witnesses"):
            verify_transfer_handoff("receiver", self.intent, self.intent.tx, self.local, None)

    def test_issuance_receipt_requires_the_actual_anchor_vin(self):
        anchor = _parent(b"a", Output(10_000, _owner_lock(HOLDER)))
        sponsor = _parent(b"s", Output(50_000, _owner_lock(OTHER_HOLDER)))
        token = Output(10_000, number(1))
        state = TokenState(anchor.outpoint, RULE, HOLDER)
        policy = TransferPolicy(anchor.outpoint, RULE, {token.script: state}.get, PROFILE)
        issuance = build_issuance(anchor, sponsor, token, policy=policy, issuer_key=HOLDER, fee_sats=1_000)
        finalized = issuance.tx.with_script(0, number(4)).with_script(1, number(5))
        point = Outpoint(finalized.txid_wire(), 0)
        wrong_parent = _recipient(point, (issuance.sponsor_vin,))
        with self.assertRaisesRegex(ValueError, "issuance anchor"):
            verify_issuance_handoff("issuer", issuance, finalized, wrong_parent, None)

    @unittest.skipIf(HAS_HANDOFF, "the shared handoff module is installed")
    def test_missing_shared_interface_is_explicit(self):
        with self.assertRaisesRegex(RuntimeError, "lacks the SPV Token detached-receipt interface"):
            verify_transfer_handoff("receiver", self.intent, self.final, self.local, None)

    @unittest.skipUnless(HAS_HANDOFF, "requires the shared detached-receipt interface from #226")
    def test_shared_handoff_rejects_mismatches_and_marks_fixture_unavailable(self):
        from fourthgraph.verification.detached_receipt import Receipt, RecipientPolicy

        observed = []

        def fixture(claim, proof, opening):
            observed.append((claim, proof, opening))
            return True

        local = RecipientPolicy(PROFILE.profile_id, PROFILE.verifier_build, PROFILE.verification_key_sha256,
                                (1,), self.outpoint,
                                512, 512, "fixture", fixture)
        parents = ((1, self.intent.token_inputs[0].utxo.outpoint),)
        proof = Receipt(PROFILE.profile_id, parents, self.outpoint, b"fixture proof", b"fixture opening")
        verdict = verify_transfer_handoff("receiver", self.intent, self.final, local, proof)
        self.assertEqual((verdict.proof_status, verdict.reason), ("unavailable", "fixture_accepted"))
        self.assertEqual((verdict.script_execution, verdict.chain_observation), ("not_run", "not_run"))
        claim, payload, opening = observed[0]
        self.assertEqual(claim.actual_output, self.final.outputs[0])
        self.assertEqual(claim.actual_output.value, 4_000)
        self.assertEqual(claim.parents, parents)
        self.assertEqual((payload, opening), (proof.proof, proof.opening))

        sibling = replace(proof, output=Outpoint(self.final.txid_wire(), 1))
        wrong_parent = replace(proof, parents=((1, self.intent.sponsor.outpoint),))
        for candidate, reason in ((sibling, "output_mismatch"), (wrong_parent, "parent_mismatch")):
            with self.subTest(reason=reason):
                verdict = verify_transfer_handoff("receiver", self.intent, self.final, local, candidate)
                self.assertEqual((verdict.proof_status, verdict.reason), ("rejected", reason))
        self.assertEqual(len(observed), 1)
