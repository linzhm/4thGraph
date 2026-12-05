"""Exercise issuance preparation using locally configured fixture locks."""

from dataclasses import replace
from hashlib import sha256
import unittest

from fourthgraph.bsv.spend import UTXO
from fourthgraph.bsv.transaction import MAX_MONEY, Input, Outpoint, Output, Transaction, hash256, preimage_forkid

from issuance_intent import build_issuance, check_issuance
from payment_intent import SIGHASH, ReceiptProfile, TokenState, TransferPolicy, _owner_lock


ISSUER = bytes.fromhex("0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798")
SPONSOR = bytes.fromhex("02c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5")
HOLDER = bytes.fromhex("0379be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798")
RULE = "fixture-issuance-v1"
PROFILE = ReceiptProfile("fixture-receipt", "test-only build", "0" * 64)
FEE = 1_000


def _previous(marker, output):
    return UTXO(Transaction((Input(marker * 32, 0),), (output,)), 0)


class IssuanceIntentTest(unittest.TestCase):
    def setUp(self):
        self.anchor = _previous(b"a", Output(20_000, _owner_lock(ISSUER)))
        self.sponsor = _previous(b"s", Output(50_000, _owner_lock(SPONSOR)))
        self.locks = {}
        self.policy = TransferPolicy(self.anchor.outpoint, RULE, self.locks.get, PROFILE)
        self.initial_output = self.token_output(10_000)

    def token_output(self, units, *, anchor=None, rule=RULE):
        state = TokenState(anchor or self.anchor.outpoint, rule, units, HOLDER)
        script = b"\x6a\x20" + sha256(repr(state).encode()).digest()
        self.locks[script] = state
        return Output(1_000, script)

    def build(self, *, anchor=None, sponsor=None, token_output=None, issuer_key=ISSUER):
        return build_issuance(anchor or self.anchor, sponsor or self.sponsor, token_output or self.initial_output,
                              policy=self.policy, issuer_key=issuer_key, fee_sats=FEE)

    def check(self, tx):
        return check_issuance(tx, self.anchor, self.sponsor, policy=self.policy, issuer_key=ISSUER, fee_sats=FEE)

    def test_issuance_preserves_anchor_and_binds_both_signing_requests(self):
        intent = self.build()
        self.assertEqual(intent.tx.outputs, (self.initial_output, self.anchor.output,
                                             Output(48_000, self.sponsor.output.script)))
        self.assertEqual(intent.token_outputs[0].vout, 0)
        self.assertEqual(intent.token_outputs[0].state.units, 10_000)
        self.assertEqual(intent.receipt_profile, PROFILE)
        self.assertEqual(intent.anchor_return_vout, 1)
        self.assertEqual(intent.sponsor_change_vout, 2)
        self.assertEqual(intent.budget.carrier_topup_sats, 1_000)
        self.assertEqual(intent.budget.auxiliary_net_sats, 0)
        self.assertEqual(intent.budget.fee_sats, 1_000)
        self.assertEqual(self.check(intent.tx), intent)

        reversed_intent = self.check(replace(intent.tx, inputs=intent.tx.inputs[::-1]))
        requests = reversed_intent.issuer_signing_request(), reversed_intent.sponsor_signing_request(SPONSOR)
        for request, prev, index, role in zip(requests, (self.anchor, self.sponsor), (1, 0),
                                               ("issuer", "sponsor"), strict=True):
            with self.subTest(role=role):
                self.assertEqual((request.input_index, request.outpoint, request.authorizer, request.sighash),
                                 (index, prev.outpoint, role, SIGHASH))
                self.assertEqual(request.digest, hash256(preimage_forkid(
                    reversed_intent.tx, index, prev.output.value, prev.output.script, SIGHASH,
                )))
        with self.assertRaisesRegex(ValueError, "sponsor public key"):
            intent.sponsor_signing_request(ISSUER)

    def test_sponsor_covers_carrier_and_fee_with_no_implicit_anchor_funding(self):
        exact = _previous(b"s", Output(2_000, self.sponsor.output.script))
        intent = self.build(sponsor=exact)
        self.assertEqual(intent.tx.outputs, (self.initial_output, self.anchor.output))
        self.assertIsNone(intent.sponsor_change_vout)
        insufficient = _previous(b"s", Output(1_999, self.sponsor.output.script))
        with self.assertRaisesRegex(ValueError, "cannot cover"):
            self.build(sponsor=insufficient)

    def test_rejects_wrong_anchor_issuer_and_sponsor_roles(self):
        impostor = _previous(b"x", self.anchor.output)
        with self.assertRaisesRegex(ValueError, "pinned anchor"):
            self.build(anchor=impostor)
        with self.assertRaisesRegex(ValueError, "controlled by the issuer"):
            self.build(issuer_key=SPONSOR)
        with self.assertRaisesRegex(ValueError, "cannot also be the sponsor"):
            self.build(sponsor=self.anchor)
        with self.assertRaisesRegex(ValueError, "ordinary P2PKH sponsor"):
            self.build(sponsor=_previous(b"x", self.initial_output))

    def test_rejects_wrong_duplicate_or_extra_actual_inputs(self):
        tx = self.build().tx
        issuer, sponsor = tx.inputs
        for inputs in ((replace(issuer, vout=1), sponsor), (issuer, issuer), (issuer, sponsor, Input(b"x" * 32, 0))):
            with self.subTest(inputs=inputs), self.assertRaisesRegex(ValueError, "actual approved anchor"):
                self.check(replace(tx, inputs=inputs))

    def test_rejects_redirected_or_underfunded_return_and_extra_outputs(self):
        tx = self.build().tx
        token, anchor_return, change = tx.outputs
        for outputs in ((token, replace(anchor_return, script=change.script), change),
                        (token, replace(anchor_return, value=19_999), replace(change, value=48_001)),
                        (token, anchor_return, change, self.token_output(1)),
                        (token, anchor_return, change, Output(0, change.script)),
                        (token, anchor_return)):
            with self.subTest(outputs=outputs), self.assertRaisesRegex(ValueError, "issuance outputs differ"):
                self.check(replace(tx, outputs=outputs))

    def test_rejects_noncanonical_one_sat_sponsor_change(self):
        sponsor = _previous(b"s", Output(2_001, self.sponsor.output.script))
        tx = self.build(sponsor=sponsor).tx
        change = replace(tx.outputs[-1], value=True)
        with self.assertRaisesRegex(ValueError, "invalid satoshi amount"):
            check_issuance(replace(tx, outputs=(*tx.outputs[:-1], change)), self.anchor, sponsor,
                           policy=self.policy, issuer_key=ISSUER, fee_sats=FEE)

    def test_rejects_oversupply_wrong_rule_wrong_carrier_and_overflow(self):
        for units in (0, 9_999, 10_001, 2**64):
            with self.subTest(units=units), self.assertRaisesRegex(ValueError, "fixed supply"):
                self.build(token_output=self.token_output(units))
        with self.assertRaisesRegex(ValueError, "different issuance anchor or rule"):
            self.build(token_output=self.token_output(10_000, anchor=Outpoint(b"x" * 32, 0)))
        with self.assertRaisesRegex(ValueError, "different issuance anchor or rule"):
            self.build(token_output=self.token_output(10_000, rule="wrong-rule"))
        with self.assertRaisesRegex(ValueError, "noncanonical carrier"):
            self.build(token_output=replace(self.initial_output, value=999))
        huge = _previous(b"s", Output(MAX_MONEY, self.sponsor.output.script))
        with self.assertRaisesRegex(ValueError, "total transaction inputs"):
            self.build(sponsor=huge)


if __name__ == "__main__":
    unittest.main()
