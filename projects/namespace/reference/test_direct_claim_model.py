"""Synthetic heights and unsigned transactions only. No node or wallet."""
from dataclasses import replace
from hashlib import sha256
import unittest
from namespace_project.direct_claim_model import lease_choices, preview_resumed_bid, reopen_projection
from namespace_project.direct_fixed_lease import lease_candidate, lease_state, RENEWAL_CREDITS

import test_direct_fixed_delivery as delivery
from namespace_project.direct_claim_model import AssumedPair, preview_open, preview_step
from namespace_project.direct_fixed_bid import tx, payments

LONG_TEST_ONLY = 365 * 86400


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
        options = dict(action=action, delay_seconds=LONG_TEST_ONLY, elapsed_seconds=0,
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
        for duration in (None, False, 0, -1):
            with self.assertRaises(ValueError):
                self.step(parent, 200, 204, "settle", delay_seconds=duration)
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

    def test_hard_cutoff_and_late_competition(self):
        parent = self.bid.transaction
        for age in (1, 2, 3):
            self.assertEqual(self.step(parent, 203, 203 + age, "settle")["outcome"], "outside_phase")
        for age in (4, 5):
            self.assertEqual(self.step(parent, 203, 203 + age, "settle")["outcome"], "unsigned_template_matches")
        for elapsed in (LONG_TEST_ONLY - 1, LONG_TEST_ONLY, LONG_TEST_ONLY + 1):
            def check(action):
                return self.step(parent, 203, 60000, action, elapsed_seconds=elapsed)["outcome"]
            self.assertEqual(check("bid"), "outside_phase")
            self.assertEqual(check("settle"), "unsigned_template_matches")
            self.assertEqual(check("reopen"), "outside_phase" if elapsed < LONG_TEST_ONLY else "model_only_reopen")
        self.assertEqual(self.step(parent, 203, 60000, "reopen", elapsed_seconds=None)["outcome"],
                         "insufficient_evidence")
        for action in ("reopen", "settle"):
            spent = AssumedPair(parent.txid(), 203, 60000, (False, False))
            self.assertEqual(self.step(parent, 203, 60001, action, assumed=spent)["outcome"],
                             "insufficient_evidence")

    def test_nonpaying_reopen_then_paid_bid(self):
        parent, f = self.opened.transaction, self.fixture
        race = self.step(parent, 200, 60000, "reopen", elapsed_seconds=LONG_TEST_ONLY)
        projection = reopen_projection(f.policy, parent)
        self.assertEqual(projection.outputs, parent.outputs[:2])
        self.assertEqual([(i.txid, i.vout) for i in projection.inputs], [(parent.txid_wire(), j) for j in (0, 1)])
        self.assertEqual(preview_resumed_bid(f.policy, parent, race=race, confirmed_projection=None)["outcome"],
                         "insufficient_evidence")
        def resumed(table, price):
            return preview_resumed_bid(f.policy, parent, race=race, confirmed_projection=projection.txid(),
                                       funding_raw=f.sponsor.serialize(), funding_vout=1, table=table,
                                       bidder=f.winner, zone=f.winning_zone, quote=price, prefix_payees=f.payees,
                                       min_fee_sats=5000, max_fee_sats=5000)
        result = resumed(self.opened.opening_table, 71400)
        bid = f.bid(replace(self.opened, transaction=projection)).transaction
        self.assertEqual(result["unsigned_bid_sha256"], sha256(bid.serialize()).hexdigest())
        self.assertEqual(result["successor"]["round_id"], race["round_id"])
        self.assertEqual([o.value for o in bid.outputs], [21999, 1, 67200, *([66] * 6), 3804])
        self.assertEqual(bid.outputs[2].script, payments.p2pkh_lock(f.opener))
        for table, price in ((self.bid.successor_table, 71400), (self.opened.opening_table, 71399)):
            with self.assertRaises(ValueError):
                resumed(table, price)
        self.assertEqual(self.step(bid, 60001, 60004, "settle")["outcome"], "outside_phase")
        self.assertEqual(self.step(bid, 60001, 60005, "settle")["outcome"], "unsigned_template_matches")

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

    def test_last_bid_block_and_missing_clock(self):
        parent = self.opened.transaction
        self.assertEqual(self.step(parent, 200, 203, "bid", elapsed_seconds=LONG_TEST_ONLY)["outcome"],
                         "unsigned_template_matches")
        self.assertEqual(self.step(parent, 200, 204, "bid")["outcome"], "outside_phase")
        for action in ("settle", "reopen"):
            report = self.step(parent, 200, 204, action, elapsed_seconds=None)
            self.assertEqual((report["execution"], report["outcome"]), ("unavailable", "insufficient_evidence"))
        self.assertEqual(self.step(parent, 200, 204, "settle",
                                   assumed=AssumedPair(parent.txid(), 200, 203, (False, False)))["outcome"],
                         "insufficient_evidence")
