"""Neutral synthetic chain-view fixture; no real chain, assets, or network."""

from dataclasses import replace
from unittest import TestCase

from fourthgraph.bsv.transaction import Outpoint, hash256
from fourthgraph.replay.chain_evidence import (
    ChainPolicy, HeaderSnapshot, MerkleProof, OutpointObservation, replay_chain_evidence,
)


def header(parent, root, nonce):
    # Deterministic header-shaped records, not mined blocks.
    return b"\x01\x00\x00\x00" + parent + root + bytes(8) + nonce.to_bytes(4, "little")


class ChainEvidenceTests(TestCase):
    def setUp(self):
        left, middle, txid = (hash256(name) for name in (b"left", b"middle", b"target"))
        self.outpoint = Outpoint(txid, 1)
        left_subtree = hash256(left + middle)
        root = hash256(left_subtree + hash256(txid + txid))
        anchor = header(bytes(32), hash256(b"anchor"), 1)
        self.payment = header(hash256(anchor), root, 2)
        next_header = header(hash256(self.payment), hash256(b"next"), 3)
        self.headers = HeaderSnapshot("fixture", (anchor, self.payment, next_header))
        self.policy = ChainPolicy(
            "fixture", 100, hash256(anchor), hash256(next_header), 2, "reviewer-snapshot",
        )
        self.proof = MerkleProof(hash256(self.payment), 2, 3, (txid, left_subtree))
        self.observation = self.at(self.policy.tip_hash, "unspent", "fixture:102")

    def at(self, tip, status, evidence_id):
        return OutpointObservation("fixture", tip, self.outpoint, "reviewer-snapshot", evidence_id, status)

    def replay(self, observation=None, **changes):
        return replay_chain_evidence(
            changes.get("policy", self.policy), changes.get("headers", self.headers),
            self.outpoint, changes.get("proof", self.proof), observation=observation,
        )

    def test_reports_threshold_and_attributed_status_separately(self):
        report = self.replay(self.observation)
        self.assertEqual(report.headers, "matched_reviewer_tip")
        self.assertEqual(report.adopted_tip, self.policy.tip_hash)
        self.assertEqual((report.included_height, report.adopted_tip_height), (101, 102))
        self.assertEqual((report.inclusion, report.confirmation, report.confirmations),
                         ("included", "threshold_met", 2))
        self.assertEqual((report.observed_status, report.observation_scope), ("unspent", "at_adopted_tip"))
        self.assertEqual(report.observation_source, "reviewer-snapshot")
        self.assertEqual(report.observation_evidence_id, "fixture:102")
        missing = self.replay()
        self.assertEqual((missing.confirmation, missing.observed_status, missing.observation_scope),
                         ("threshold_met", "unknown", "missing"))
        status_without_proof = self.replay(self.observation, proof=None)
        self.assertEqual((status_without_proof.inclusion, status_without_proof.observed_status),
                         ("unknown", "unspent"))

    def test_low_confirmation_depth(self):
        report = self.replay(policy=replace(self.policy, min_confirmations=3))
        self.assertEqual((report.inclusion, report.confirmation, report.confirmations),
                         ("included", "insufficient", 2))

    def test_uncorrelated_observation_does_not_establish_status(self):
        variants = (
            (replace(self.observation, tip_hash=hash256(self.payment)), "different_tip"),
            (replace(self.observation, outpoint=Outpoint(self.outpoint.txid, 0)), "wrong_outpoint"),
            (replace(self.observation, network="other"), "wrong_network"),
            (replace(self.observation, source="other"), "source_not_accepted"),
            (replace(self.observation, evidence_id=""), "invalid_observation"),
        )
        for observation, reason in variants:
            with self.subTest(reason=reason):
                report = self.replay(observation)
                self.assertEqual((report.observed_status, report.observation_scope), ("unknown", reason))

    def test_wrong_chain_or_broken_continuity_does_not_adopt_tip(self):
        anchor, _, last = self.headers.headers
        for snapshot in (
            replace(self.headers, network="other"),
            replace(self.headers, headers=(anchor, last)),
            replace(self.headers, headers=(anchor, b"", last)),
        ):
            with self.subTest(snapshot=snapshot):
                report = self.replay(self.observation, headers=snapshot)
                self.assertEqual((report.headers, report.adopted_tip), ("snapshot_mismatch", None))
                self.assertEqual((report.inclusion, report.confirmation), ("unknown", "unknown"))
                self.assertEqual((report.observed_status, report.observation_scope), ("unknown", "tip_unavailable"))

    def test_later_spend_observation_does_not_erase_inclusion(self):
        later = header(self.policy.tip_hash, hash256(b"later"), 4)
        policy = replace(self.policy, tip_hash=hash256(later))
        snapshot = replace(self.headers, headers=(*self.headers.headers, later))
        stale = self.replay(self.observation, policy=policy, headers=snapshot)
        self.assertEqual((stale.observed_status, stale.observation_scope), ("unknown", "different_tip"))
        spent = self.replay(self.at(policy.tip_hash, "spent", "fixture:103"), policy=policy, headers=snapshot)
        self.assertEqual((spent.inclusion, spent.confirmations, spent.observed_status), ("included", 3, "spent"))

    def test_alternate_adopted_tip_demotes_old_confirmation_and_observation(self):
        anchor = self.headers.headers[0]
        fork = header(hash256(anchor), hash256(b"alternative"), 5)
        snapshot = replace(self.headers, headers=(anchor, fork))
        report = self.replay(self.observation, policy=replace(self.policy, tip_hash=hash256(fork)), headers=snapshot)
        self.assertEqual((report.headers, report.inclusion, report.confirmation),
                         ("matched_reviewer_tip", "block_not_on_view", "unknown"))
        self.assertEqual((report.observed_status, report.observation_scope), ("unknown", "different_tip"))

    def test_invalid_merkle_reference_never_reports_confirmations(self):
        for proof in (
            replace(self.proof, siblings=self.proof.siblings[:1]),
            replace(self.proof, siblings=(hash256(b"other leaf"), self.proof.siblings[1])),
            replace(self.proof, index=0),
        ):
            with self.subTest(proof=proof):
                report = self.replay(proof=proof)
                self.assertEqual((report.inclusion, report.confirmation, report.confirmations),
                                 ("invalid_merkle_proof", "unknown", None))
