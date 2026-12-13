"""Exercise the complete-source checker against the persistent Lease node fixture."""

from hashlib import sha256
from contextlib import contextmanager
import json
import os
from pathlib import Path
from struct import pack
import sys
import unittest
from unittest.mock import patch

from test_bsv_coverage import block, tx
from test_bsv_transfer import CHECKOUT, HAS_CRYPTOGRAPHY
from test_gossip import _event


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / part) for part in ("python", "fourthgraph")]
from yns_beef import export_beef_v1, verify_beef_v1
from yns_gossip import ConfirmedEvents
from yns_namespace import approved_session, load_namespace
from yns_lease_lineage import LeaseSourceVerifier, verify_lease_lineage
from yns_outpoint_observation import verify_lease_coverage, verify_lease_spend


RECEIPT = os.environ.get("YNS_LEASE_REGTEST_RECEIPT")
RECEIPT_SHA256 = os.environ.get("YNS_LEASE_REGTEST_SHA256")
GENESIS = bytes.fromhex("0f9188f13cb7b2c71f2a335e3a4fc328bf5beb436012afca590b1a11466e2206")
PAYOUT = bytes.fromhex("4f99bbf75707e44bc2afa65337dece914e817aac")


class LeaseSourceStateTests(unittest.TestCase):
    def test_failed_source_recheck_preserves_state_and_fork_is_independent(self):
        from types import SimpleNamespace

        @contextmanager
        def fail_on_exit(_checkout):
            yield
            raise ValueError("source recheck failed")

        verifier = LeaseSourceVerifier.__new__(LeaseSourceVerifier)
        verifier._head, verifier._root_confirmed = "old head", "old root"
        fork = verifier.fork()

        def advance(staged, *args, **kwargs):
            staged._head, staged._root_confirmed = "new head", "new root"
            return {}

        with patch("yns_lease_lineage.approved_session", fail_on_exit), \
             patch.object(LeaseSourceVerifier, "_advance", advance):
            with self.assertRaisesRegex(ValueError, "source recheck failed"):
                fork.advance(b"", SimpleNamespace(_checkout="checkout"), target="", final_outpoint={})
        self.assertEqual((fork._head, fork._root_confirmed), ("old head", "old root"))
        self.assertEqual((verifier._head, verifier._root_confirmed), ("old head", "old root"))


@unittest.skipUnless(
    RECEIPT and CHECKOUT and HAS_CRYPTOGRAPHY,
    "set YNS_LEASE_REGTEST_RECEIPT and YNS_4THGRAPH_CHECKOUT and install cryptography",
)
class LeaseSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = Path(RECEIPT).read_bytes()
        if RECEIPT_SHA256 is not None and sha256(raw).hexdigest() != RECEIPT_SHA256:
            raise ValueError("unexpected SHA-256 for the locally trusted regtest receipt")
        cls.archive = json.loads(raw)
        # This test adapter treats the local node run as its out-of-band
        # fixture configuration. The verifier reads only the supplied policy,
        # outpoints, BEEF bytes and independently configured header view.
        cls.authentic_root = cls.archive["root_outpoint"]
        txid, vout = cls.archive["lifecycle"]["last_eligible_outpoint"].split(":")
        cls.requested_lease = {"txid": txid, "vout": int(vout)}
        cls.source = cls.archive["beef_v1"]
        cls.target = cls.source["target"]
        with approved_session(CHECKOUT):
            namespace = load_namespace(CHECKOUT)
            cls.lease = namespace.compile_lease(renewal_recipient=PAYOUT)
            cls.program = namespace.compile_root(
                chain_id=GENESIS, payout_hash=PAYOUT, lease_code=cls.lease.code, credential_amount=22_000,
            )

    def setUp(self):
        self.enterContext(approved_session(CHECKOUT))
        self.feed = ConfirmedEvents(self.source["checkpoint"], CHECKOUT)
        self.feed.register_branch(self.source["headers"], self.source["transaction_counts"], target=self.target)
        self.payload = bytes.fromhex(self.source["full"]["hex"])

    def _verify(self, payload, *, target=None, root=None, final=None):
        return verify_lease_lineage(
            payload, self.feed, target=self.target if target is None else target,
            root_outpoint=self.authentic_root if root is None else root,
            final_outpoint=self.requested_lease if final is None else final,
            program=self.program, lease=self.lease,
        )

    def _import_fixture_events(self):
        for event in verify_beef_v1(self.payload, self.feed, target=self.target):
            self.feed.ingest(event)

    def test_full_node_receipt_reconstructs_source_without_trusting_stage_labels(self):
        recovered = self._verify(self.payload)
        self.assertEqual(
            [event["operation"] for event in recovered["events"]],
            ["root", "allocation", "open", "bid", "bid", "settle", "update", "transfer", "renew"],
        )
        self.assertEqual(recovered["lease_outpoint"], self.requested_lease)
        self.assertEqual(recovered["expiry_height"], 230)
        self.assertEqual(recovered["currentness"], "not_checked")
        self.assertEqual(self.feed.inventory(), [])

    def test_missing_bid_transfer_or_terminal_only_cannot_prove_the_lineage(self):
        with self.assertRaisesRegex(ValueError, "exact independently configured Root"):
            self._verify(bytes.fromhex(self.source["terminal_only"]["hex"]))
        self._import_fixture_events()
        confirmed = self._verify(self.payload)
        for operation in ("bid", "transfer"):
            with self.subTest(omitted=operation):
                omit = next(event["txid"] for event in confirmed["events"] if event["operation"] == operation)
                txids = [item["txid"] for item in self.feed.inventory() if item["txid"] != omit]
                partial = export_beef_v1(self.feed, target=self.target, txids=txids)
                with self.assertRaisesRegex(ValueError, "missing confirmed YNS predecessor"):
                    self._verify(partial)

    def test_absent_or_wrong_root_role_and_unrequested_output_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "exact independently configured Root"):
            self._verify(self.payload, root={"txid": "aa" * 32, "vout": 0})
        with self.assertRaisesRegex(ValueError, "exact independently configured Root"):
            self._verify(self.payload, root=self.authentic_root | {"vout": 1})
        with self.assertRaisesRegex(ValueError, "Lease must be output zero"):
            self._verify(self.payload, final=self.requested_lease | {"vout": 1})

    def test_native_late_spend_still_fails_selected_height_rule(self):
        self._import_fixture_events()
        late = self.archive["lifecycle"]["late_renewal"]
        late_transaction = bytes.fromhex(late["transaction_hex"])
        previous = bytes.fromhex(self.target)[::-1]
        headers, counts = [], {}
        # The signed late spend came from the node. Build a synthetic extension
        # to put its point proof at that exact height without assuming its
        # unarchived headers or executing it again.
        for height in range(self.feed.target_height(self.target) + 1, late["height"] + 1):
            rows = [tx(unlock=b"\x04" + pack("<I", height))]
            if height == late["height"]:
                rows.append(late_transaction)
            selected, previous = block(previous, rows, height)
            header_hash = previous[::-1].hex()
            headers.append(selected["header_hex"])
            counts[header_hash] = len(rows)
        self.feed.register_branch(headers, counts, target=header_hash)
        self.feed.ingest(_event(selected, 1))
        old_source = self._verify(self.payload, target=header_hash)
        self.assertEqual(old_source["expiry_height"], self.feed.target_height(header_hash))
        self.assertEqual(old_source["currentness"], "not_checked")
        payload = export_beef_v1(self.feed, target=header_hash)
        with self.assertRaisesRegex(ValueError, "did not confirm before expiry"):
            self._verify(payload, target=header_hash, final={"txid": late["txid"], "vout": 0})

    def test_incremental_deltas_reach_the_same_lease_without_resending_the_prefix(self):
        self._import_fixture_events()
        full = self._verify(self.payload)
        verifier = LeaseSourceVerifier(root_outpoint=self.authentic_root, program=self.program, lease=self.lease)
        for event in full["events"]:
            payload = export_beef_v1(self.feed, target=self.target, txids=[event["txid"]])
            small = verifier.advance(payload, self.feed, target=self.target,
                                     final_outpoint={"txid": event["txid"], "vout": 0})
            self.assertEqual(small["events"], [event])
            self.assertLess(len(payload), len(self.payload))
        self.assertEqual(small["lease_outpoint"], full["lease_outpoint"])
        self.assertEqual(small["owner_hash"], full["owner_hash"])
        self.assertEqual(small["zone_root"], full["zone_root"])
        self.assertEqual(small["expiry_height"], full["expiry_height"])
        self.assertEqual(small["currentness"], "not_checked")

    def test_incremental_cut_rejects_skipped_steps_and_orphaned_checkpoint(self):
        self._import_fixture_events()
        full = self._verify(self.payload)
        verifier = LeaseSourceVerifier(root_outpoint=self.authentic_root, program=self.program, lease=self.lease)
        root, allocation, opening, bid, next_bid = full["events"][:5]
        prefix = export_beef_v1(self.feed, target=self.target,
                               txids=[row["txid"] for row in (root, allocation, opening, bid)])
        verifier.advance(prefix, self.feed, target=self.target, final_outpoint={"txid": bid["txid"], "vout": 0})
        with self.assertRaisesRegex(ValueError, "missing confirmed YNS predecessor"):
            verifier.advance(
                export_beef_v1(self.feed, target=self.target, txids=[root["txid"], self.requested_lease["txid"]]),
                self.feed, target=self.target, final_outpoint=self.requested_lease,
            )

        competing, digest = block(bytes.fromhex(opening["block_hash"])[::-1],
                                  [tx(unlock=b"\x04" + pack("<I", bid["height"]))], bid["height"])
        fork = digest[::-1].hex()
        self.feed.register_branch([competing["header_hex"]], {fork: 1}, target=fork)
        with self.assertRaisesRegex(ValueError, "checkpoint is outside the selected branch"):
            verifier.advance(export_beef_v1(self.feed, target=fork, txids=[root["txid"]]),
                             self.feed, target=fork, final_outpoint=self.authentic_root)
        retry = verifier.advance(
            export_beef_v1(self.feed, target=self.target, txids=[root["txid"], next_bid["txid"]]),
            self.feed, target=self.target, final_outpoint={"txid": next_bid["txid"], "vout": 0},
        )
        self.assertEqual(retry["events"], [next_bid])

    def test_full_coverage_includes_spends_in_the_lease_creation_block(self):
        real_events = verify_beef_v1(self.payload, self.feed, target=self.target)
        issued = self._verify(self.payload)["events"][-1]
        original = next(event for event in real_events if event["block_hash"] == issued["block_hash"])
        later = self.archive["lifecycle"]["late_renewal"]
        # Place two node-signed transactions into a synthetic block on the
        # verified prefix. This tests coverage of same-block spends.
        parent = self.feed.block_at_height(self.target, issued["height"] - 1)
        rows = [tx(unlock=b"\x04" + pack("<I", issued["height"])),
                bytes.fromhex(original["transaction_hex"]), bytes.fromhex(later["transaction_hex"])]
        selected, digest = block(bytes.fromhex(parent)[::-1], rows, issued["height"])
        target = digest[::-1].hex()
        self.feed.register_branch([selected["header_hex"]], {target: len(rows)}, target=target)
        for event in real_events:
            if event is not original:
                self.feed.ingest(event)
        self.feed.ingest(_event(selected, 1))
        proof = export_beef_v1(self.feed, target=target)
        verifier = LeaseSourceVerifier(root_outpoint=self.authentic_root, program=self.program, lease=self.lease)
        verifier.advance(proof, self.feed, target=target, final_outpoint=self.requested_lease)

        with self.assertRaisesRegex(ValueError, "every block"):
            verify_lease_coverage(verifier, self.feed, target=target, blocks=[])
        incomplete = selected | {"transactions": selected["transactions"][:2]}
        with self.assertRaisesRegex(ValueError, "transaction count mismatch"):
            verify_lease_coverage(verifier, self.feed, target=target, blocks=[incomplete])
        result = verify_lease_coverage(verifier, self.feed, target=target, blocks=[selected])
        self.assertEqual(result["status"], "spent")
        self.assertIsNone(result["lease"])
        self.assertEqual([entry["spending_txid"] for entry in result["spends"]], [later["txid"]])

        self.feed.ingest(_event(selected, 2))
        point = export_beef_v1(self.feed, target=target, txids=[later["txid"]])
        confirmed_spend = verify_lease_spend(verifier, self.feed, target=target, spending_beef=point)
        self.assertEqual(confirmed_spend["currentness"], "verified_spend_inclusion")
        self.assertEqual(confirmed_spend["spend"], result["spends"][0])
        wrong_branch = self.target
        with self.assertRaises(ValueError):
            verify_lease_spend(verifier, self.feed, target=wrong_branch, spending_beef=point)


if __name__ == "__main__":
    unittest.main()
