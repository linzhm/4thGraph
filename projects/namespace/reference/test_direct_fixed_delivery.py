"""OPEN and SETTLE construction around the existing 1/16 BID."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import unittest

from namespace_project.direct_fixed_bid import payments, prepare_bid, script, tx
from namespace_project.direct_fixed_delivery import free_output, prepare_open, prepare_settle
from namespace_project.direct_fixed_source import RESERVE, TERM_FIXTURE, compile_source

PROFILE = Path(__file__).parent / "fixtures" / "direct-fixed-experiment/public-profile.json"


class DirectFixedDeliveryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        profile = json.loads(PROFILE.read_bytes())
        cls.payees = tuple(bytes.fromhex(item) for item in profile["prefix_payees"])
        cls.policy = compile_source(bytes.fromhex(profile["chain_id"]), cls.payees)
        cls.opener, cls.winner = b"\x11" * 20, b"\x22" * 20
        cls.initial_zone, cls.winning_zone = b"\x33" * 32, b"\x44" * 32
        cls.gate = 114
        cls.parent = tx.Transaction((tx.Input(b"\x55" * 32, 0),), (free_output(cls.policy),))
        funding = payments.p2pkh_lock(cls.winner)
        cls.sponsor = tx.Transaction(
            (tx.Input(b"\x66" * 32, 0),),
            tuple(tx.Output(amount, funding) for amount in (72_200, 76_400, 5_000)),
        )

    def opening(self, **kwargs):
        options = dict(bidder=self.opener, zone=self.initial_zone, gate_height=self.gate,
                       min_fee_sats=5_000, max_fee_sats=5_000)
        options.update(kwargs)
        return prepare_open(self.policy, self.parent.serialize(), 0, self.sponsor.serialize(), 0, **options)

    def bid(self, opened):
        return prepare_bid(
            self.policy, opened.transaction.serialize(), self.sponsor.serialize(), 1, opened.opening_table,
            bidder=self.winner, zone=self.winning_zone, quote=71_400, prefix_payees=self.payees,
            min_fee_sats=5_000, max_fee_sats=5_000,
        )

    def settlement(self, parent, **kwargs):
        options = dict(min_fee_sats=5_000, max_fee_sats=5_000)
        options.update(kwargs)
        return prepare_settle(self.policy, parent.serialize(), self.sponsor.serialize(), 2, **options)

    def test_open_pays_the_floor_and_commits_its_exact_free_outpoint(self):
        opened = self.opening()
        unsigned = opened.transaction
        self.assertEqual(opened.fee_sats, 5_000)
        self.assertEqual([item.outpoint() for item in unsigned.inputs], [
            tx.Input(self.parent.txid_wire(), 0).outpoint(), tx.Input(self.sponsor.txid_wire(), 0).outpoint(),
        ])
        self.assertEqual([output.value for output in unsigned.outputs],
                         [21_999, 1, 1_050, 1_050, 1_050, 1_050, 1_050, 1_050, 60_900])
        self.assertEqual([output.script for output in unsigned.outputs[2:]],
                         [payments.p2pkh_lock(payee) for payee in (*self.payees, self.payees[0])])
        round_id = sha256(
            self.policy.domain + unsigned.inputs[0].outpoint() + self.gate.to_bytes(4, "little")
        ).digest()
        state = unsigned.outputs[0].script[2:139]
        quote = (67_200).to_bytes(8, "little")
        self.assertEqual(opened.opening_table, self.opener + quote)
        self.assertEqual(state[1:85], round_id + self.opener + self.initial_zone)
        self.assertEqual(state[97:137], sha256(opened.opening_table).digest() + quote)

    def test_settlement_consumes_both_actual_pair_outputs_and_keeps_winner(self):
        latest = self.bid(self.opening()).transaction
        settlement = self.settlement(latest)
        candidate = settlement.transaction
        self.assertEqual(candidate.locktime, self.gate - 1)
        self.assertEqual([item.sequence for item in candidate.inputs], [0xFFFFFFFE, 0xFFFFFFFE, 0xFFFFFFFF])
        self.assertEqual([(item.txid, item.vout) for item in candidate.inputs],
                         [(latest.txid_wire(), 0), (latest.txid_wire(), 1), (self.sponsor.txid_wire(), 2)])
        round_id = latest.outputs[0].script[3:35]
        fields = (b"\x03" + round_id + self.winner + self.winning_zone + TERM_FIXTURE.to_bytes(4, "little")
                  + bytes(8) + tx.hash256(self.parent.outputs[0].serialize()))
        self.assertEqual(candidate.outputs, (
            tx.Output(RESERVE, script.push(fields) + b"\xab" + self.policy.lease_code),
        ))
        self.assertEqual(settlement.fee_sats, 5_000)
        for index, witness in enumerate(settlement.covenant_script_sigs):
            image = tx.preimage_forkid(candidate, index, latest.outputs[index].value, self.policy.auction_code, 0x41)
            self.assertEqual(witness, script.push(candidate.inputs[2].outpoint()) + script.push(b"") + script.push(image))

    def test_assemble_only_requests_the_funding_digest_for_the_exact_candidate(self):
        opened = self.opening()
        for result, funding_index in ((opened, 1), (self.settlement(self.bid(opened).transaction), 2)):
            with self.subTest(funding_index=funding_index):
                calls = []

                def signer(*args):
                    calls.append(args)
                    return b"\x01\x01"

                sponsor = self.sponsor.outputs[result.transaction.inputs[funding_index].vout]
                digest = tx.hash256(
                    tx.preimage_forkid(result.transaction, funding_index, sponsor.value, sponsor.script, 0x41)
                )
                signed = result.assemble(signer)
                self.assertEqual(calls, [(self.sponsor, result.transaction, funding_index, digest)])
                self.assertEqual(signed.inputs[funding_index].script, b"\x01\x01")
                self.assertEqual(tuple(item.script for item in signed.inputs[:funding_index]), result.covenant_script_sigs)
                with self.assertRaises(ValueError):
                    result.assemble(lambda *_: b"")

    def test_rejects_bad_fee_context_and_noncanonical_inputs(self):
        with self.assertRaisesRegex(ValueError, "approved range"):
            self.opening(max_fee_sats=4_999)
        latest = self.bid(self.opening()).transaction
        with self.assertRaisesRegex(ValueError, "approved range"):
            self.settlement(latest, min_fee_sats=5_001)
        for raw in (latest.serialize() + b"\x00", b"\x00" * 2_000_001):
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):
                prepare_settle(self.policy, raw, self.sponsor.serialize(), 2, min_fee_sats=1, max_fee_sats=5_000)
        with self.assertRaisesRegex(ValueError, "predecessor output"):
            self.settlement(replace(latest, outputs=(latest.outputs[0], replace(latest.outputs[1], value=2))))
        with self.assertRaisesRegex(ValueError, "index zero"):
            prepare_open(
                self.policy, self.parent.serialize(), 1, self.sponsor.serialize(), 0,
                bidder=self.opener, zone=self.initial_zone, gate_height=self.gate, min_fee_sats=1, max_fee_sats=5_000,
            )


if __name__ == "__main__":
    unittest.main()
