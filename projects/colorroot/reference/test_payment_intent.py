"""Exercise transfer preflight over exact TxOuts and archived payment bodies."""

from dataclasses import replace
from hashlib import new, sha256
import json
import lzma
from pathlib import Path
import runpy
import unittest

from fourthgraph.bsv.native_payments import p2pkh_lock
from fourthgraph.bsv.spend import UTXO
from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction, hash256, preimage_forkid

from payment_intent import TokenState, TransferPolicy, build_transfer, check_transfer


# Public keys for deterministic fixtures only.
ALICE = bytes.fromhex("0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798")
BOB = b"\x03" + ALICE[1:]
SPONSOR = bytes.fromhex("02c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5")
RULE = "fixture-token-rule"
MINER_FEE = 1_000
RAW_GRAPH = Path(__file__).resolve().parents[1] / "experiments" / "raw-graph"


def owner_lock(key):
    return p2pkh_lock(new("ripemd160", sha256(key).digest()).digest())


def previous_output(label, output):
    parent = Transaction((Input(sha256(label.encode()).digest(), 0),), (output,))
    return UTXO(parent, 0)


class PaymentIntentTest(unittest.TestCase):
    def setUp(self):
        self.sponsor = previous_output("sponsor", Output(50_000, owner_lock(SPONSOR)))
        self.anchor = previous_output("issuer-right", Output(1_000, owner_lock(ALICE)))
        self.locks = {}
        self.policy = TransferPolicy(self.anchor.outpoint, RULE, self.locks.get)
        self.full = previous_output("10000 units", self.token_output(ALICE, 10_000))
        self.left = previous_output("4000 units", self.token_output(ALICE, 4_000))
        self.right = previous_output("6000 units", self.token_output(BOB, 6_000))
        self.full_payment = self.token_output(BOB, 10_000)

    def token_output(self, owner, units, *, anchor=None, rule=RULE):
        anchor = anchor or self.anchor.outpoint
        metadata = anchor.text().encode() + rule.encode() + units.to_bytes(8, "little") + owner
        script = b"\x6a\x20" + sha256(metadata).digest()
        self.locks[script] = TokenState(anchor, rule, units, owner)
        return Output(1_000, script)

    def build(self, previous, outputs, *, policy=None, **kwargs):
        return build_transfer(previous, outputs, policy=policy or self.policy, fee_sats=MINER_FEE, **kwargs)

    def check(self, tx, previous, *, policy=None, fee_sats=MINER_FEE, **kwargs):
        return check_transfer(tx, previous, policy=policy or self.policy, fee_sats=fee_sats, **kwargs)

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

    def test_split_funds_miner_fee_and_extra_carrier_with_ordinary_bsv(self):
        outputs = self.token_output(BOB, 4_000), self.token_output(ALICE, 6_000)
        intent = self.build((self.full, self.sponsor), outputs)
        self.assertEqual(intent.tx.outputs, (*outputs, Output(48_000, self.sponsor.output.script)))
        self.assertEqual(intent.budget.carrier_topup_sats, 1_000)
        self.assertEqual(intent.budget.fee_sats, 1_000)
        self.assertIsNone(intent.carrier_refund_vout)

    def test_distinct_parent_merge_refunds_released_carrier_to_chosen_holder(self):
        previous = self.left, self.sponsor, self.right
        intent = self.build(previous, (self.full_payment,), refund_key=BOB)
        self.assertEqual([item.vin for item in intent.token_inputs], [0, 2])
        self.assertEqual(intent.carrier_refund_vout, 1)
        self.assertEqual(intent.sponsor_change_vout, 2)
        self.assertEqual(intent.tx.outputs[1:], (Output(1_000, owner_lock(BOB)),
                                                 Output(49_000, owner_lock(SPONSOR))))
        with self.assertRaisesRegex(ValueError, "input holder"):
            self.build(previous, (self.full_payment,), refund_key=SPONSOR)
        with self.assertRaisesRegex(ValueError, "input holder"):
            self.build(previous, (self.full_payment,))

        # Retargeting the same refund amount leaves the mined fee unchanged.
        outputs = intent.tx.outputs[0], Output(1_000, owner_lock(SPONSOR)), intent.tx.outputs[2]
        with self.assertRaisesRegex(ValueError, "carrier refund"):
            self.check(replace(intent.tx, outputs=outputs), previous, refund_key=BOB)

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
            self.build((self.left, foreign_holding, self.sponsor), (self.full_payment,), refund_key=BOB)

    def test_forth_rejects_inflation_and_extra_token_output(self):
        previous = self.left, self.sponsor
        with self.assertRaisesRegex(ValueError, "Forth conservation"):
            self.build(previous, (self.token_output(BOB, 4_001),))

        pay = self.token_output(BOB, 4_000)
        intent = self.build(previous, (pay,))
        extra = self.token_output(BOB, 1)
        smaller_change = replace(intent.tx.outputs[1], value=48_000)
        amended = replace(intent.tx, outputs=(pay, extra, smaller_change))
        with self.assertRaisesRegex(ValueError, "Forth conservation"):
            self.check(amended, previous)

    def test_fee_and_sponsor_change_must_match_independently(self):
        previous = self.full, self.sponsor
        draft = self.build(previous, (self.full_payment,)).tx
        for fee in (1_001, None):
            with self.subTest(fee=fee), self.assertRaisesRegex(ValueError, "approved (miner )?fee"):
                self.check(draft, previous, fee_sats=fee)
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


class ArchivedPaymentIntentTest(unittest.TestCase):
    def test_full_and_split_use_actual_archived_prevouts_and_lock_bytes(self):
        with lzma.open(RAW_GRAPH / "evidence" / "colorroot.json.xz", "rt") as archive:
            document = json.load(archive)
        raw_rules = json.loads((RAW_GRAPH / "rules.json").read_text())
        txid, vout = raw_rules["anchor"].split(":")
        anchor = Outpoint(bytes.fromhex(txid)[::-1], int(vout))
        token_codec = runpy.run_path(str(RAW_GRAPH / "contract.py"))["Token"]

        def open_token(script):
            token = token_codec.read(Output(1_000, script))
            if token is not None:
                return TokenState(token.anchor, raw_rules["artifact_sha256"], token.units, token.owner)
            return None

        policy = TransferPolicy(anchor, raw_rules["artifact_sha256"], open_token)
        for name, units, change in (("full", (10_000,), 49_000), ("split", (4_000, 6_000), 48_000)):
            with self.subTest(name=name):
                case = document["cases"][name]
                tx = Transaction.parse(bytes.fromhex(document["transactions"][case["txid"]]))
                parents = tuple(UTXO(Transaction.parse(bytes.fromhex(document["transactions"][i.txid[::-1].hex()])),
                                     i.vout) for i in tx.inputs)
                audited = check_transfer(tx, parents, policy=policy, fee_sats=case["fee_sats"])
                self.assertEqual(audited.tx.txid(), case["txid"])
                self.assertEqual(tuple(item.state.units for item in audited.token_outputs), units)
                self.assertEqual(audited.budget.sponsor_change_sats, change)


if __name__ == "__main__":
    unittest.main()
