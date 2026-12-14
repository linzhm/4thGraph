"""Synthetic heights and unsigned transactions only. No node or wallet."""
from hashlib import sha256
import unittest
from namespace_project.direct_claim_model import lease_choices
from namespace_project.direct_fixed_lease import lease_candidate, lease_state, RENEWAL_CREDITS

import test_direct_fixed_delivery as delivery
from namespace_project.direct_claim_model import AssumedPair, preview_open, preview_step
from namespace_project.direct_fixed_bid import tx, payments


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
        options = dict(action=action,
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

    def test_lease_race(self):
        f = self.fixture
        lease = f.settlement(self.bid.transaction).transaction
        old = lease_state(f.policy, lease.outputs[0])
        renewal = lease_candidate(f.policy, lease.serialize(), f.sponsor.serialize(), 2, action="renew",
                                  owner=old.owner, zone=old.zone, credits=old.credits + RENEWAL_CREDITS)
        def choices(live, late):
            return lease_choices(f.policy, lease, live_txid=live, beyond_grace=late)
        self.assertEqual(choices(lease.txid(), False)["actions"], ("renew",))
        race = choices(lease.txid(), True)
        self.assertEqual(race["actions"], ("renew", "open"))
        self.assertEqual(race["outpoint"], (renewal.inputs[0].txid[::-1].hex(), 0))
        for live in (None, renewal.txid(), self.opened.transaction.txid()):
            self.assertEqual(choices(live, True)["actions"], ())
        self.assertEqual(choices(lease.txid(), None)["actions"], ())

    def test_direct_payment_then_delivery_without_timeout(self):
        parent = self.opened.transaction
        raised = self.step(parent, 200, 203, "bid")
        latest = self.bid.transaction
        self.assertEqual(raised["unsigned_bid_sha256"], sha256(latest.serialize()).hexdigest())
        self.assertEqual([o.value for o in latest.outputs], [21999, 1, 67200, *([66] * 6), 3804])
        self.assertEqual(latest.outputs[2].script, payments.p2pkh_lock(self.fixture.opener))
        spent = AssumedPair(parent.txid(), 200, 203, (False, False))
        self.assertEqual(self.step(parent, 200, 204, "settle", assumed=spent)["outcome"],
                         "insufficient_evidence")
        self.assertEqual(self.step(latest, 203, 206, "settle")["outcome"], "outside_phase")
        for height in (207, 60000, 1000000):
            self.assertEqual(self.step(latest, 203, height, "bid")["outcome"], "outside_phase")
            report = self.step(latest, 203, height, "settle")
            self.assertEqual(report["outcome"], "unsigned_template_matches")
            self.assertEqual(report["lease_output_sha256"], raised["successor"]["lease_output_sha256"])
            self.assertEqual(report["execution"], "unavailable")
        with self.assertRaises(ValueError):
            self.step(latest, 203, 60000, "reopen")
