"""Verify signed Zone publication is atomic and references stay exact."""

from dataclasses import asdict, replace
from hashlib import sha256
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fourthgraph" / "namespace"))
from bsv_signed_zone_store import ArchiveRef, SignedZoneStore, VerifiedArchive


class SignedZoneStoreTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "zones.sqlite"
        self.store = SignedZoneStore(self.path, max_archive_bytes=256)
        self.v1 = VerifiedArchive("11" * 32, "22" * 32, 114, 1, "33" * 32, "pay.mo")

    def publish(self, data, checked=None, **options):
        return self.store.publish(data, lambda _: checked or self.v1, **options)

    def reference(self, data, checked=None):
        return ArchiveRef(**asdict(checked or self.v1), object_digest=sha256(data).hexdigest(), size=len(data))

    def test_reference_is_a_small_canonical_hint_and_fetch_binds_exact_bytes(self):
        result = self.publish(b"archive")
        self.assertEqual(result.status, "accepted")
        ref = result.reference
        self.assertEqual(ArchiveRef.decode(ref.encode()), ref)
        with self.assertRaisesRegex(ValueError, "canonical"):
            ArchiveRef.decode(ref.encode() + b"\n")
        with self.assertRaises(ValueError):
            ArchiveRef.decode(json.dumps({"schema": "yns.signed-zone-ref/1", "size": True}).encode())
        self.assertEqual(self.store.fetch(ref.object_digest, ref.size), b"archive")
        self.assertIsNone(self.store.fetch(ref.object_digest, ref.size + 1))
        self.assertIsNone(self.store.inventory(ref.scope, ref.target, ref.height + 1))
        self.assertEqual(self.store.discover("pay.mo", ref.target, ref.height), ref)
        with self.assertRaisesRegex(ValueError, "advertised digest"):
            self.publish(b"modified", reference=ref)
        with self.assertRaisesRegex(ValueError, "differs from verification"):
            self.publish(b"archive", reference=replace(ref, scope="ff" * 32))
        with self.assertRaisesRegex(ValueError, "bounded"):
            self.publish(b"0" * 257)

    def test_replay_same_payload_or_rewrap_is_idempotent_but_later_view_can_be_filled(self):
        accepted = self.publish(b"first")
        for payload in (b"first", b"re-encoded with identical signed meaning"):
            duplicate = self.publish(payload)
            self.assertEqual(duplicate.status, "duplicate")
            self.assertEqual(duplicate.reference, accepted.reference)
        later = replace(self.v1, target="55" * 32, height=115)
        published = self.publish(b"later-view proof for same snapshot", later)
        self.assertEqual(published.status, "accepted")
        self.assertEqual(self.store.inventory(later.scope, later.target, later.height), published.reference)
        self.assertEqual(self.store.inventory(self.v1.scope, self.v1.target, self.v1.height), accepted.reference)

    def test_conflict_quarantines_every_view_and_higher_sequence_can_resume(self):
        accepted = self.publish(b"first")
        changed = replace(self.v1, target="55" * 32, height=115, snapshot_digest="44" * 32)
        conflict = self.publish(b"different signed snapshot at same sequence", changed)
        self.assertEqual(conflict.status, "conflict")
        self.assertIsNone(conflict.reference)
        self.store = SignedZoneStore(self.path, max_archive_bytes=256)
        self.assertIsNone(self.store.inventory(self.v1.scope, self.v1.target, self.v1.height))
        self.assertEqual(self.publish(b"first").status, "conflict")
        higher = replace(changed, sequence=2)
        ready = self.publish(b"valid successor", higher)
        self.assertEqual(ready.status, "accepted")
        self.assertEqual(self.publish(b"first").status, "rollback")
        self.assertIsNone(self.store.inventory(self.v1.scope, self.v1.target, self.v1.height))
        self.assertEqual(self.store.discover(higher.domain, higher.target, higher.height), ready.reference)
        self.assertEqual(self.store.fetch(accepted.reference.object_digest, accepted.reference.size), b"first")

    def test_failed_verification_or_sql_write_leaves_head_and_objects_unchanged(self):
        accepted = self.publish(b"first")
        update = replace(self.v1, sequence=2, snapshot_digest="44" * 32)

        def reject(_):
            raise ValueError("policy does not bind this view")

        with self.assertRaisesRegex(ValueError, "policy"):
            self.store.publish(b"rejected", reject)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TRIGGER reject_view BEFORE INSERT ON signed_zone_views
                          WHEN new.sequence = 2 BEGIN SELECT RAISE(ABORT, 'injected write failure'); END""")
        raw = b"valid but write fails"
        with self.assertRaisesRegex(sqlite3.IntegrityError, "injected write failure"):
            self.publish(raw, update)
        self.store = SignedZoneStore(self.path, max_archive_bytes=256)
        self.assertIsNone(self.store.fetch(sha256(raw).hexdigest(), len(raw)))
        self.assertEqual(self.store.inventory(self.v1.scope, self.v1.target, self.v1.height), accepted.reference)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DROP TRIGGER reject_view")
        self.assertEqual(self.publish(raw, update).status, "accepted")

    def test_notice_stages_exact_bytes_per_origin_and_selected_view(self):
        ref = self.reference(b"archive")
        raw = b"canonical notice"
        digest = sha256(raw).hexdigest()
        staged = self.store.stage_notice("sender-a", raw, ref)
        self.assertEqual(staged, {"status": "staged", "origin": "sender-a", "notice_id": digest})
        self.assertEqual(self.store.stage_notice("sender-a", raw, ref), staged)
        self.assertIsNone(self.store.read_notice("sender-b", digest))
        with self.assertRaisesRegex(ValueError, "differs"):
            self.store.stage_notice("sender-a", raw, replace(ref, height=115))
        later = replace(ref, target="55" * 32, height=115)
        self.store.stage_notice("sender-b", raw, later)
        reopened = SignedZoneStore(self.path, max_archive_bytes=256)
        self.assertEqual(reopened.read_notice("sender-a", digest), (raw, ref, False))
        self.assertEqual(reopened.read_notice("sender-b", digest), (raw, later, False))
        self.assertEqual(reopened.pending_notices(ref.target, ref.height, limit=1),
                         [{"origin": "sender-a", "notice_id": digest}])
        self.assertEqual(reopened.pending_notices(ref.target, later.height), [])
        with self.assertRaises(ValueError):
            reopened.pending_notices(ref.target, ref.height, limit=257)
        with self.assertRaisesRegex(ValueError, "bounded"):
            reopened.stage_notice("sender-a", b"x" * 4097, ref)

    def test_notice_acceptance_and_archive_roll_back_together(self):
        first = self.publish(b"first")
        update = replace(self.v1, sequence=2, snapshot_digest="44" * 32)
        raw, payload = b"new archive", b"notice for new archive"
        ref = self.reference(raw, update)
        notice = ("sender", self.store.stage_notice("sender", payload, ref)["notice_id"])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TRIGGER reject_notice BEFORE UPDATE OF applied_object ON signed_zone_notices
                          BEGIN SELECT RAISE(ABORT, 'injected notice failure'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "injected notice failure"):
            self.publish(raw, update, reference=ref, notice=notice)
        self.assertEqual(self.store.read_notice(*notice), (payload, ref, False))
        self.assertIsNone(self.store.fetch(ref.object_digest, ref.size))
        self.assertEqual(self.store.inventory(ref.scope, ref.target, ref.height), first.reference)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DROP TRIGGER reject_notice")
        self.assertEqual(self.publish(raw, update, reference=ref, notice=notice).status, "accepted")
        self.assertEqual(self.store.read_notice(*notice), (payload, ref, True))
        self.assertEqual(self.store.pending_notices(ref.target, ref.height), [])

        newer = replace(update, sequence=3, snapshot_digest="55" * 32)
        self.assertEqual(self.publish(b"newer archive", newer).status, "accepted")
        reopened = SignedZoneStore(self.path, max_archive_bytes=256)
        self.assertEqual(reopened.read_notice(*notice), (payload, ref, True))
        self.assertEqual(reopened.fetch(ref.object_digest, ref.size), raw)

    def test_pending_cursor_reaches_later_work_after_unavailable_notices(self):
        for index in range(33):
            self.store.stage_notice("earlier-peer", f"notice {index}".encode(), self.reference(b"unavailable"))
        raw = b"available archive"
        reference = self.reference(raw)
        staged = self.store.stage_notice("later-peer", b"available notice", reference)
        key = {field: staged[field] for field in ("origin", "notice_id")}

        def pending(**options):
            return self.store.pending_notices(reference.target, reference.height, **options)

        first_page = pending()
        self.assertEqual(len(first_page), 32)
        last = first_page[-1]
        second_page = pending(after=(last["origin"], last["notice_id"]))
        self.assertEqual(len(second_page), 2)
        self.assertEqual(second_page[-1], key)
        self.assertEqual(pending(after=(key["origin"], key["notice_id"])), [])
        self.assertEqual(self.publish(raw, reference=reference,
                                      notice=(key["origin"], key["notice_id"])).status, "accepted")
        self.assertEqual(pending(after=(last["origin"], last["notice_id"])), second_page[:1])

    def test_notice_duplicates_bind_retained_bytes_and_refuse_rollback_and_conflict(self):
        selected = self.publish(b"original").reference
        digest = self.store.stage_notice("sender", b"exact duplicate", selected)["notice_id"]
        key = ("sender", digest)
        duplicate = self.publish(b"original", reference=selected, notice=key)
        self.assertEqual((duplicate.status, duplicate.reference), ("duplicate", selected))
        self.assertTrue(self.store.read_notice(*key)[2])

        raw = b"same signed snapshot, different bytes"
        rewrap = self.reference(raw)
        rewrap_key = ("sender", self.store.stage_notice("sender", b"semantic duplicate", rewrap)["notice_id"])
        with self.assertRaisesRegex(ValueError, "staged notice"):
            self.publish(raw, reference=rewrap, notice=key)
        result = self.publish(raw, reference=rewrap, notice=rewrap_key)
        self.assertEqual((result.status, result.reference), ("duplicate", selected))
        self.assertFalse(self.store.read_notice(*rewrap_key)[2])

        conflict = replace(self.v1, snapshot_digest="44" * 32)
        conflict_ref = self.reference(b"conflicting", conflict)
        conflict_key = ("sender", self.store.stage_notice("sender", b"conflict", conflict_ref)["notice_id"])
        self.assertEqual(self.publish(b"conflicting", conflict, reference=conflict_ref,
                                      notice=conflict_key).status, "conflict")
        self.assertFalse(self.store.read_notice(*conflict_key)[2])
        self.assertEqual(self.publish(b"higher", replace(conflict, sequence=2)).status, "accepted")
        self.assertEqual(self.publish(raw, reference=rewrap, notice=rewrap_key).status, "rollback")
        self.assertFalse(self.store.read_notice(*rewrap_key)[2])
        self.assertTrue(self.store.read_notice(*key)[2])


if __name__ == "__main__":
    unittest.main()
