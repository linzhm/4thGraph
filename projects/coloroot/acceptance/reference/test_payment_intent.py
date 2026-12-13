"""Exercise colored-satoshi transfer preflight over exact TxOuts."""

from dataclasses import replace
from hashlib import new, sha256
import unittest

from fourthgraph.bsv.native_payments import p2pkh_lock
from projects.coloroot.protocol.spend import UTXO
from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction, hash256, preimage_forkid

from payment_intent import TokenState, TransferPolicy, build_transfer, check_transfer


# Public keys for deterministic fixtures only.
ALICE = bytes.fromhex("0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798")
BOB = b"\x03" + ALICE[1:]
SPONSOR = bytes.fromhex("02c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5")
RULE = "fixture-token-rule"
MINER_FEE = 1_000


def owner_lock(key):
    return p2pkh_lock(new("ripemd160", sha256(key).digest()).digest())


def previous_output(label, output):
    parent = Transaction((Input(sha256(label.encode()).digest(), 0),), (output,))
    return UTXO(parent, 0)


class PaymentIntentTest(unittest.TestCase):
    def setUp(self):
        self.sponsor = previous_output("sponsor", Output(50_000, owner_lock(SPONSOR)))
        self.anchor = previous_output("issuer-right", Output(10_000, owner_lock(ALICE)))
        self.locks = {}
        self.policy = TransferPolicy(self.anchor.outpoint, RULE, self.locks.get)
        self.full = previous_output("10000 units", self.token_output(ALICE, 10_000))
        self.left = previous_output("4000 units", self.token_output(ALICE, 4_000))
        self.right = previous_output("6000 units", self.token_output(BOB, 6_000))
        self.full_payment = self.token_output(BOB, 10_000)

    def token_output(self, owner, units, *, anchor=None, rule=RULE):
        anchor = anchor or self.anchor.outpoint
        metadata = anchor.text().encode() + rule.encode() + owner
        script = b"\x6a\x20" + sha256(metadata).digest()
        self.locks[script] = TokenState(anchor, rule, owner)
        return Output(units, script)

    def build(self, previous, outputs, *, policy=None):
        return build_transfer(previous, outputs, policy=policy or self.policy, fee_sats=MINER_FEE)

    def check(self, tx, previous, *, policy=None, fee_sats=MINER_FEE):
        return check_transfer(tx, previous, policy=policy or self.policy, fee_sats=fee_sats)

    def test_full_transfer_and_sponsor_request_bind_actual_input_order(self):
        previous = self.sponsor, self.full
        intent = self.build(previous, (self.full_payment,))
        self.assertEqual([item.vin for item in intent.token_inputs], [1])
        self.assertEqual([item.vout for item in intent.token_outputs], [0])
        self.assertEqual(intent.sponsor_vin, 0)
        self.assertEqual(intent.budget.sponsor_change_sats, 49_000)
        self.assertEqual(self.check(intent.tx, previous[::-1]), intent)
        request = intent.sponsor_signing_request(SPONSOR)
        self.assertEqual(request.input_index, 0)
        self.assertEqual(request.outpoint, self.sponsor.outpoint)
        self.assertEqual(request.sighash, 0x41)
        self.assertEqual(request.digest, hash256(preimage_forkid(intent.tx, 0, 50_000,
                                                                 self.sponsor.output.script, 0x41)))
        with self.assertRaisesRegex(ValueError, "sponsor public key"):
            intent.sponsor_signing_request(BOB)

    def test_split_keeps_thousand_sat_fee_entirely_in_ordinary_bsv(self):
        outputs = self.token_output(BOB, 4_000), self.token_output(ALICE, 6_000)
        intent = self.build((self.full, self.sponsor), outputs)
        self.assertEqual(intent.tx.outputs, (*outputs, Output(49_000, self.sponsor.output.script)))
        self.assertEqual(tuple(item.units for item in intent.token_outputs), (4_000, 6_000))
        self.assertEqual(intent.budget.fee_sats, 1_000)

    def test_distinct_parent_merge_keeps_all_colored_sats_in_token_output(self):
        previous = self.left, self.sponsor, self.right
        intent = self.build(previous, (self.full_payment,))
        self.assertEqual([item.vin for item in intent.token_inputs], [0, 2])
        self.assertEqual(tuple(item.units for item in intent.token_inputs), (4_000, 6_000))
        self.assertEqual(intent.sponsor_change_vout, 1)
        self.assertEqual(intent.tx.outputs, (self.full_payment, Output(49_000, owner_lock(SPONSOR))))

        # Burning one colored satoshi and returning it to the sponsor leaves the same miner fee.
        token, change = intent.tx.outputs
        outputs = replace(token, value=9_999), replace(change, value=49_001)
        with self.assertRaisesRegex(ValueError, "Forth conservation"):
            self.check(replace(intent.tx, outputs=outputs), previous)

    def test_rejects_wrong_or_duplicate_actual_prevouts(self):
        previous = self.full, self.sponsor
        draft = self.build(previous, (self.full_payment,)).tx
        token_input, fee_input = draft.inputs
        cases = ((replace(token_input, vout=1), fee_input), (token_input, token_input, fee_input))
        for inputs, diagnostic in zip(cases, ("vin 0", "duplicate outpoint"), strict=True):
            with self.subTest(diagnostic=diagnostic), self.assertRaisesRegex(ValueError, diagnostic):
                self.check(replace(draft, inputs=inputs), previous)

    def test_reserved_anchor_and_foreign_color_cannot_become_fee_or_token_inputs(self):
        foreign = Outpoint(b"\xff" * 32, 0)
        foreign_holding = previous_output("foreign 6000 units", self.token_output(BOB, 6_000, anchor=foreign))
        with self.assertRaisesRegex(ValueError, "reserved for issuance"):
            self.build((self.full, self.anchor), (self.full_payment,))
        with self.assertRaisesRegex(ValueError, "different issuance anchor or rule"):
            self.build((self.left, foreign_holding, self.sponsor), (self.full_payment,))

    def test_forth_rejects_inflation_and_extra_token_output(self):
        previous = self.left, self.sponsor
        with self.assertRaisesRegex(ValueError, "Forth conservation"):
            self.build(previous, (self.token_output(BOB, 4_001),))

        pay = self.token_output(BOB, 4_000)
        intent = self.build(previous, (pay,))
        extra = self.token_output(BOB, 1)
        self.assertEqual(pay.script, extra.script)
        smaller_change = replace(intent.tx.outputs[1], value=48_999)
        amended = replace(intent.tx, outputs=(pay, extra, smaller_change))
        with self.assertRaisesRegex(ValueError, "Forth conservation"):
            self.check(amended, previous)

    def test_fee_and_sponsor_change_must_match_independently(self):
        previous = self.full, self.sponsor
        draft = self.build(previous, (self.full_payment,)).tx
        for fee in (1_001, None, 0):
            with self.subTest(fee=fee), self.assertRaisesRegex(ValueError, "approved (miner )?fee"):
                self.check(draft, previous, fee_sats=fee)
        with self.assertRaisesRegex(ValueError, "positive approved miner fee"):
            build_transfer(previous, (self.full_payment,), policy=self.policy, fee_sats=0)
        wrong_change = replace(draft.outputs[-1], script=owner_lock(BOB))
        with self.assertRaisesRegex(ValueError, "sponsor change"):
            self.check(replace(draft, outputs=(draft.outputs[0], wrong_change)), previous)

    def test_only_exact_p2pkh_or_approved_auxiliary_roles_are_allowed(self):
        with self.assertRaisesRegex(ValueError, "requires a P2PKH sponsor"):
            self.build((self.full,), (self.full_payment,))
        unknown = previous_output("auxiliary and not P2PKH", Output(2_000, b"\x51"))
        previous = self.full, unknown, self.sponsor
        with self.assertRaisesRegex(ValueError, "unsupported input lock at vin 1"):
            self.build(previous, (self.full_payment,))

        aux = Output(2_500, b"\x51")
        approved = replace(self.policy, approved_auxiliary_inputs=(unknown.outpoint,),
                           approved_auxiliary_outputs=(aux,))
        intent = self.build(previous, (self.full_payment,), policy=approved)
        self.assertEqual(intent.auxiliary_vins, (1,))
        self.assertEqual(intent.auxiliary_vouts, (1,))
        self.assertEqual(intent.budget.auxiliary_net_sats, 500)
        self.assertEqual(intent.tx.outputs[-1], Output(48_500, self.sponsor.output.script))
        with self.assertRaisesRegex(ValueError, "auxiliary outputs differ"):
            self.check(intent.tx, previous, policy=replace(approved, approved_auxiliary_outputs=(
                replace(aux, value=2_499),)))
        with self.assertRaisesRegex(ValueError, "overlaps token or sponsor"):
            self.build(previous, (self.full_payment,), policy=replace(
                approved, approved_auxiliary_inputs=(unknown.outpoint, self.sponsor.outpoint)))
        with self.assertRaisesRegex(ValueError, "overlaps a token or ordinary"):
            self.build(previous, (self.full_payment,), policy=replace(
                approved, approved_auxiliary_outputs=(Output(2_000, self.sponsor.output.script),)))


if __name__ == "__main__":
    unittest.main()
