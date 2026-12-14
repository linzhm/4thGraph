"""Synthetic heights and unsigned transactions only. No node or wallet."""
from hashlib import sha256
import unittest
from unittest.mock import patch

import test_direct_fixed_delivery as delivery
from namespace_project.direct_claim_model import AssumedPair, preview_open, preview_step
from namespace_project.direct_fixed_bid import tx, payments

LONG_TEST_ONLY = 4320


class ClaimModel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Use the existing compiler and unsigned construction fixture.
        delivery.DirectFixedDeliveryTest.setUpClass()
        cls.fixture = delivery.DirectFixedDeliveryTest()
        cls.opened = cls.fixture.opening()
        cls.bid = cls.fixture.bid(cls.opened)

    def step(self, parent, h, inclusion, action, **overrides):
        f = self.fixture
        options = dict(action=action, claim_blocks=LONG_TEST_ONLY,
                       assumed=AssumedPair(parent.txid(), h, inclusion - 1, (True, True)),
                       funding_raw=f.sponsor.serialize(), funding_vout=2,
                       min_fee_sats=5000, max_fee_sats=5000)
        if action == "bid":
            options.update(funding_vout=1, table=self.opened.opening_table, bidder=f.winner,
                           zone=f.winning_zone, quote=71400, prefix_payees=f.payees)
        options.update(overrides)
        return preview_step(f.policy, parent.serialize(), **options)

    def test_open_bid_and_reconfirmed_deadline(self):
        f = self.fixture
        opened = preview_open(f.policy, f.parent.serialize(), 0, f.sponsor.serialize(), 0,
                              bidder=f.opener, zone=f.initial_zone, gate_height=f.gate,
                              min_fee_sats=5000, max_fee_sats=5000)
        for height in (201, 202, 203):
            first = self.step(self.opened.transaction, 200, height, "bid")
            self.assertEqual(first["outcome"], "unsigned_template_matches")
            self.assertEqual(first["lease_output_sha256"], opened["lease_output_sha256"])
            self.assertEqual(first["first_claim"], 204)
            self.assertEqual(self.step(self.opened.transaction, 200, height, "settle")["outcome"],
                             "outside_phase")
        # Last eligible BID confirms at 203. No CLOSE, no second winner input.
        latest = self.bid.transaction
        self.assertEqual(self.step(latest, 203, 204, "settle")["outcome"], "outside_phase")
        result = self.step(latest, 203, 207, "settle")
        self.assertEqual(result["first_claim"], 207)
        self.assertEqual(result["winner"], f.winner.hex())
        self.assertEqual(result["lease_output_sha256"], first["successor"]["lease_output_sha256"])
        self.assertNotEqual(result["lease_output_sha256"], opened["lease_output_sha256"])
        self.assertFalse(result["enforced"])

    def test_exclusivity_and_reopening(self):
        parent = self.opened.transaction
        for duration in (LONG_TEST_ONLY, LONG_TEST_ONLY + 1):
            for height in (204, 203 + duration):
                for action, expected in (("bid", "outside_phase"), ("settle", "unsigned_template_matches")):
                    result = self.step(parent, 200, height, action, claim_blocks=duration)
                    self.assertEqual(result["outcome"], expected)
            for action, expected in (("bid", "unsigned_template_matches"), ("settle", "claim_expired")):
                result = self.step(parent, 200, 204 + duration, action, claim_blocks=duration)
                self.assertEqual((result["phase"], result["outcome"]), ("reopened", expected))

    def test_unrelated_fee_payer_cannot_change_delivery(self):
        parent = self.bid.transaction
        sponsor = tx.Transaction((tx.Input(b"z" * 32, 0),),
                                 (tx.Output(5000, payments.p2pkh_lock(b"x" * 20)),))
        result = self.step(parent, 203, 207, "settle", funding_raw=sponsor.serialize(), funding_vout=0)
        self.assertEqual(result["outcome"], "unsigned_template_matches")
        self.assertEqual(result["lease_output_sha256"],
                         self.step(parent, 203, 207, "settle")["lease_output_sha256"])
        with self.assertRaises(ValueError):
            self.step(parent, 203, 207, "settle", max_fee_sats=4999)

    def test_conflicting_gate_and_missing_facts(self):
        parent = self.opened.transaction
        self.assertEqual(self.step(parent, 105, 109, "settle")["outcome"], "legacy_gate_conflict")
        for facts in (None, AssumedPair(parent.txid(), 200, 199, (True, True)),
                      AssumedPair(self.bid.transaction.txid(), 200, 203, (True, True)),
                      AssumedPair(parent.txid(), 200, 203, (False, True)),
                      AssumedPair(parent.txid(), 200, 203, (True, False))):
            self.assertEqual(self.step(parent, 200, 204, "settle", assumed=facts)["outcome"],
                             "insufficient_evidence")
        for duration in (None, False, 0, -1):
            with self.assertRaises(ValueError):
                self.step(parent, 200, 204, "settle", claim_blocks=duration)
        with self.assertRaises(ValueError):
            self.step(parent, 200, 203, "bid", quote=71399)

    def test_same_pair_and_height_different_confirmation(self):
        parent = self.bid.transaction
        # Identical raw parent, candidate and inclusion height. Only H differs.
        for h, outcome in ((203, "unsigned_template_matches"), (204, "outside_phase")):
            result = self.step(parent, h, 207, "settle")
            self.assertEqual(result["outcome"], outcome)
        early = self.fixture.settlement(parent).transaction
        self.assertLess(early.locktime, 207)
        # The fixed template cannot express the different outcomes above.
        self.assertEqual(early.locktime, 113)

    def test_no_reset_from_unconfirmed_bid_or_same_block(self):
        parent = self.opened.transaction
        self.assertEqual(self.step(parent, 200, 200, "bid")["outcome"], "insufficient_evidence")
        self.step(parent, 200, 203, "bid")
        self.assertEqual(self.step(parent, 200, 204, "settle")["outcome"], "unsigned_template_matches")
        with self.assertRaises(ValueError):
            self.step(parent, 200, 204, "close")

    def test_expiry_is_idle_until_a_same_round_raise_confirms(self):
        parent = self.opened.transaction
        reopen = 204 + LONG_TEST_ONLY
        with patch("namespace_project.direct_claim_model.prepare_bid") as bid, \
                patch("namespace_project.direct_claim_model.prepare_settle") as settle:
            for height in (reopen - 1, reopen, reopen + 100):
                idle = self.step(parent, 200, height, "observe")
                self.assertEqual(idle["outcome"], "unchanged")
                self.assertEqual(idle["pair_txid"], parent.txid())
                self.assertEqual(idle["quote_sats"], 67200)
                self.assertEqual(idle["table_sha256"], sha256(self.opened.opening_table).hexdigest())
            self.assertEqual(self.step(parent, 200, reopen + 100, "settle")["outcome"], "claim_expired")
            bid.assert_not_called()
            settle.assert_not_called()

        h = reopen + 100
        result = self.step(parent, 200, h, "bid")
        self.assertEqual(result["phase"], "reopened")
        self.assertEqual(result["round_id"], result["successor"]["round_id"])
        self.assertEqual(result["successor"]["quote_sats"], 71400)
        self.assertEqual(result["successor"]["table_sha256"], sha256(self.bid.successor_table).hexdigest())
        self.assertEqual(self.bid.successor_table, self.opened.opening_table + self.fixture.winner
                         + (71400).to_bytes(8, "little"))
        new = self.bid.transaction
        self.assertEqual(result["unsigned_bid_sha256"], sha256(new.serialize()).hexdigest())
        self.assertEqual([(i.txid, i.vout) for i in new.inputs[:2]], [(parent.txid_wire(), j) for j in (0, 1)])
        self.assertEqual([o.value for o in new.outputs], [21999, 1, 67200, *([66] * 6), 3804])
        self.assertEqual([o.script for o in new.outputs[2:]], [payments.p2pkh_lock(k) for k in
                         (self.fixture.opener, *self.fixture.payees, self.fixture.opener)])
        for age in (1, 2, 3):
            self.assertEqual(self.step(new, h, h + age, "settle")["outcome"], "outside_phase")
        self.assertEqual(self.step(new, h, h + 4, "settle")["outcome"], "unsigned_template_matches")
        self.assertEqual(self.step(new, h, h + 4 + LONG_TEST_ONLY, "settle")["outcome"], "claim_expired")

    def test_reopened_bid_rejects_invalid_predecessor_or_price(self):
        parent = self.opened.transaction
        height = 204 + LONG_TEST_ONLY
        for options in (dict(quote=71399), dict(table=self.bid.successor_table), dict(max_fee_sats=4999)):
            with self.assertRaises(ValueError):
                self.step(parent, 200, height, "bid", **options)
        for pair in ((True, False), (False, True)):
            facts = AssumedPair(parent.txid(), 200, height - 1, pair)
            self.assertEqual(self.step(parent, 200, height, "bid", assumed=facts)["outcome"],
                             "insufficient_evidence")
