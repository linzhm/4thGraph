"""Exercise issuance preparation using locally configured fixture locks."""

from dataclasses import replace
from hashlib import sha256
import unittest

from projects.coloroot.protocol.spend import UTXO
from fourthgraph.bsv.transaction import MAX_MONEY, Input, Outpoint, Output, Transaction, hash256, preimage_forkid

from check_policy import validate_issue_inputs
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
        state = TokenState(anchor or self.anchor.outpoint, rule, HOLDER)
        script = b"\x6a\x20" + sha256(repr(state).encode()).digest()
        self.locks[script] = state
        return Output(units, script)

    def build(self, *, anchor=None, sponsor=None, token_output=None, issuer_key=ISSUER):
        return build_issuance(anchor or self.anchor, sponsor or self.sponsor, token_output or self.initial_output,
                              policy=self.policy, issuer_key=issuer_key, fee_sats=FEE)

    def check(self, tx):
        return check_issuance(tx, self.anchor, self.sponsor, policy=self.policy, issuer_key=ISSUER, fee_sats=FEE)

    def test_issuance_colors_anchor_sats_and_binds_both_signing_requests(self):
        intent = self.build()
        self.assertEqual(intent.tx.outputs, (self.initial_output, Output(10_000, self.anchor.output.script),
                                             Output(49_000, self.sponsor.output.script)))
        self.assertEqual(intent.token_outputs[0].vout, 0)
        self.assertEqual(intent.token_outputs[0].units, 10_000)
        self.assertEqual(intent.receipt_profile, PROFILE)
        self.assertEqual(intent.issuer_change_vout, 1)
        self.assertEqual(intent.sponsor_change_vout, 2)
        self.assertEqual(intent.budget.auxiliary_net_sats, 0)
        self.assertEqual(intent.budget.fee_sats, 1_000)
        self.assertEqual(self.check(intent.tx), intent)

        requests = intent.issuer_signing_request(), intent.sponsor_signing_request(SPONSOR)
        for request, prev, index, role in zip(requests, (self.anchor, self.sponsor), (0, 1),
                                               ("issuer", "sponsor"), strict=True):
            with self.subTest(role=role):
                self.assertEqual((request.input_index, request.outpoint, request.authorizer, request.sighash),
                                 (index, prev.outpoint, role, SIGHASH))
                self.assertEqual(request.digest, hash256(preimage_forkid(
                    intent.tx, index, prev.output.value, prev.output.script, SIGHASH,
                )))
        with self.assertRaisesRegex(ValueError, "sponsor public key"):
            intent.sponsor_signing_request(ISSUER)

    def test_sponsor_covers_fee_independently_of_the_anchor(self):
        exact = _previous(b"s", Output(1_000, self.sponsor.output.script))
        intent = self.build(sponsor=exact)
        self.assertEqual(intent.tx.outputs, (self.initial_output, Output(10_000, self.anchor.output.script)))
        self.assertIsNone(intent.sponsor_change_vout)
        insufficient = _previous(b"s", Output(999, self.sponsor.output.script))
        with self.assertRaisesRegex(ValueError, "cannot cover"):
            self.build(sponsor=insufficient)

    def test_exact_anchor_value_needs_no_issuer_change(self):
        anchor = _previous(b"a", Output(10_000, self.anchor.output.script))
        policy = replace(self.policy, anchor=anchor.outpoint)
        output = self.token_output(10_000, anchor=anchor.outpoint)
        intent = build_issuance(anchor, self.sponsor, output, policy=policy, issuer_key=ISSUER, fee_sats=FEE)
        self.assertEqual(intent.tx.outputs, (output, Output(49_000, self.sponsor.output.script)))
        self.assertIsNone(intent.issuer_change_vout)
        self.assertEqual(intent.sponsor_change_vout, 1)

    def test_sponsor_cannot_cover_an_anchor_shortfall(self):
        anchor = _previous(b"a", Output(9_999, self.anchor.output.script))
        policy = replace(self.policy, anchor=anchor.outpoint)
        output = self.token_output(10_000, anchor=anchor.outpoint)
        with self.assertRaisesRegex(ValueError, "anchor cannot fund"):
            build_issuance(anchor, self.sponsor, output, policy=policy, issuer_key=ISSUER, fee_sats=FEE)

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

    def test_rejects_swapped_issuer_and_sponsor_inputs(self):
        tx = self.build().tx
        with self.assertRaisesRegex(ValueError, "approved anchor at vin 0"):
            self.check(replace(tx, inputs=tx.inputs[::-1]))

    def test_forth_checks_exact_outpoint_boundaries(self):
        anchor, sponsor = (txin.outpoint() for txin in self.build().tx.inputs)
        actual = anchor + sponsor
        self.assertTrue(validate_issue_inputs(actual, anchor, sponsor))
        self.assertFalse(validate_issue_inputs(sponsor + anchor, anchor, sponsor))
        self.assertFalse(validate_issue_inputs(actual + b"\x00", anchor, sponsor))
        self.assertFalse(validate_issue_inputs(actual, anchor[:-1], anchor[-1:] + sponsor))

    def test_rejects_redirected_or_underfunded_issuer_change_and_extra_outputs(self):
        tx = self.build().tx
        token, issuer_change, change = tx.outputs
        for outputs in ((token, replace(issuer_change, script=change.script), change),
                        (token, replace(issuer_change, value=9_999), replace(change, value=49_001)),
                        (token, issuer_change, change, self.token_output(1)),
                        (token, issuer_change, change, Output(0, change.script)),
                        (token, issuer_change)):
            with self.subTest(outputs=outputs), self.assertRaisesRegex(ValueError, "issuance outputs differ"):
                self.check(replace(tx, outputs=outputs))

    def test_rejects_noncanonical_one_sat_sponsor_change(self):
        sponsor = _previous(b"s", Output(1_001, self.sponsor.output.script))
        tx = self.build(sponsor=sponsor).tx
        change = replace(tx.outputs[-1], value=True)
        with self.assertRaisesRegex(ValueError, "invalid satoshi amount"):
            check_issuance(replace(tx, outputs=(*tx.outputs[:-1], change)), self.anchor, sponsor,
                           policy=self.policy, issuer_key=ISSUER, fee_sats=FEE)

    def test_rejects_oversupply_wrong_rule_and_overflow(self):
        for units in (9_999, 10_001, 2**64):
            with self.subTest(units=units), self.assertRaisesRegex(ValueError, "fixed supply"):
                self.build(token_output=self.token_output(units))
        with self.assertRaisesRegex(ValueError, "invalid colored satoshi amount"):
            self.build(token_output=self.token_output(0))
        with self.assertRaisesRegex(ValueError, "different issuance anchor or rule"):
            self.build(token_output=self.token_output(10_000, anchor=Outpoint(b"x" * 32, 0)))
        with self.assertRaisesRegex(ValueError, "different issuance anchor or rule"):
            self.build(token_output=self.token_output(10_000, rule="wrong-rule"))
        huge = _previous(b"s", Output(MAX_MONEY, self.sponsor.output.script))
        with self.assertRaisesRegex(ValueError, "total transaction inputs"):
            self.build(sponsor=huge)


if __name__ == "__main__":
    unittest.main()
