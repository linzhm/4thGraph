"""CAS receipts, recovery and interprocess races against real SQLite."""
from dataclasses import asdict, replace
from hashlib import sha256
from multiprocessing import get_context
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'fourthgraph/namespace'))
from bsv_signed_zone_store import ArchiveRef, SignedZoneStore, VerifiedArchive


def competing_writer(path, baseline, checked, payload, barrier, output):
    try:
        store = SignedZoneStore(path, max_archive_bytes=256)
        def verify(_):
            barrier.wait(timeout=15)
            return checked
        result = store.publish(payload, verify, baseline=baseline)
        output.put((result.status, payload))
    except BaseException as error:
        output.put(('error', repr(error)))


class SignedZoneCASTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'cas.sqlite'
        self.store = SignedZoneStore(self.path, max_archive_bytes=256)
        self.v1 = VerifiedArchive('11' * 32, '22' * 32, 114, 1, '33' * 32, 'pay.mo')
        self.v2 = replace(self.v1, sequence=2, snapshot_digest='44' * 32)
        self.first = self.store.publish(b'first', lambda _: self.v1).reference

    def count_objects(self):
        with sqlite3.connect(self.path) as db:
            return db.execute('SELECT COUNT(*) FROM signed_zone_objects').fetchone()[0]

    def test_atomic_apply_and_exact_idempotency_after_restart(self):
        second = self.store.publish(b'second', lambda _: self.v2, baseline=self.first)
        self.assertEqual(second.status, 'accepted')
        restarted = SignedZoneStore(self.path, max_archive_bytes=256)
        same = restarted.publish(b'second', lambda _: self.v2, baseline=self.first, reference=second.reference)
        self.assertEqual((same.status, same.reference), ('duplicate', second.reference))
        changed_baseline = replace(self.first, object_digest='ff' * 32)
        self.assertEqual(restarted.publish(b'second', lambda _: self.v2, baseline=changed_baseline).status, 'cas_mismatch')
        # A different serialization of the same signed snapshot is not an exact CAS retry.
        result = restarted.publish(b'rewrapped', lambda _: self.v2, baseline=self.first)
        self.assertEqual(result.status, 'cas_mismatch')
        self.assertIsNone(restarted.fetch(sha256(b'rewrapped').hexdigest(), len(b'rewrapped')))
        # Current-baseline no-op still requires exact bytes and full reference.
        self.assertEqual(restarted.publish(b'second', lambda _: self.v2, baseline=second.reference).status, 'duplicate')
        self.assertEqual(restarted.publish(b'rewrapped', lambda _: self.v2, baseline=second.reference).status,
                         'different_archive')
        self.assertEqual(self.count_objects(), 2)

    def test_context_and_entire_baseline_must_match_without_writes(self):
        for field, value in [('object_digest', 'ff' * 32), ('size', self.first.size + 1),
                             ('sequence', 2), ('snapshot_digest', 'ee' * 32)]:
            with self.subTest(field=field):
                self.assertEqual(self.store.publish(b'second', lambda _: self.v2,
                                                   baseline=replace(self.first, **{field: value})).status, 'cas_mismatch')
                self.assertEqual(self.store.inventory(self.first.scope, self.first.target, self.first.height), self.first)
                self.assertEqual(self.count_objects(), 1)
        for field, value in [('scope', 'aa' * 32), ('target', 'bb' * 32), ('height', 115), ('domain', 'other.mo')]:
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'scope and view'):
                self.store.publish(b'second', lambda _: self.v2, baseline=replace(self.first, **{field: value}))
        with self.assertRaisesRegex(ValueError, 'complete ArchiveRef'):
            self.store.publish(b'second', lambda _: self.v2, baseline=asdict(self.first))

    def test_obsolete_baseline_and_aba_do_not_rewind(self):
        second = self.store.publish(b'second', lambda _: self.v2, baseline=self.first).reference
        v3 = replace(self.v2, sequence=3, snapshot_digest='55' * 32)
        third = self.store.publish(b'third', lambda _: v3, baseline=second).reference
        self.assertEqual(self.store.publish(b'second', lambda _: self.v2, baseline=self.first).status, 'cas_mismatch')
        self.assertEqual(self.store.publish(b'first', lambda _: self.v1, baseline=third).status, 'rollback')
        self.assertEqual(self.store.inventory(third.scope, third.target, third.height), third)
        self.assertEqual(self.count_objects(), 3)

    def test_mismatched_baseline_never_quarantines_but_matched_equivocation_does(self):
        conflict = replace(self.v1, snapshot_digest='77' * 32)
        wrong = replace(self.first, object_digest='99' * 32)
        self.assertEqual(self.store.publish(b'conflict', lambda _: conflict, baseline=wrong).status, 'cas_mismatch')
        self.assertEqual(self.store.inventory(self.first.scope, self.first.target, self.first.height), self.first)
        self.assertEqual(self.store.publish(b'conflict', lambda _: conflict, baseline=self.first).status, 'conflict')
        self.assertIsNone(self.store.inventory(self.first.scope, self.first.target, self.first.height))
        self.assertEqual(self.store.publish(b'second', lambda _: self.v2, baseline=self.first).status, 'cas_mismatch')
        self.assertEqual(self.count_objects(), 1)

    def test_corrupt_stored_bytes_are_not_an_exact_retry(self):
        second = self.store.publish(b'second', lambda _: self.v2, baseline=self.first).reference
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE signed_zone_objects SET payload=? WHERE object_digest=?', (b'badbad', second.object_digest))
        with self.assertRaisesRegex(ValueError, 'stored archive bytes'):
            self.store.publish(b'second', lambda _: self.v2, baseline=self.first)

    def test_receipt_failure_rolls_back_head_and_object(self):
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TRIGGER reject_receipt BEFORE INSERT ON signed_zone_cas_receipts "
                       "BEGIN SELECT RAISE(ABORT, 'injected receipt failure'); END")
        with self.assertRaisesRegex(sqlite3.IntegrityError, 'injected receipt failure'):
            self.store.publish(b'second', lambda _: self.v2, baseline=self.first)
        reopened = SignedZoneStore(self.path, max_archive_bytes=256)
        self.assertEqual(reopened.inventory(self.first.scope, self.first.target, self.first.height), self.first)
        self.assertIsNone(reopened.fetch(sha256(b'second').hexdigest(), len(b'second')))
        self.assertEqual(self.count_objects(), 1)

    def test_identical_concurrent_retries_produce_one_exact_result(self):
        ctx = get_context('spawn')
        barrier, output = ctx.Barrier(2), ctx.Queue()
        workers = [ctx.Process(target=competing_writer, args=(str(self.path), self.first, self.v2, b'second', barrier, output))
                   for _ in range(2)]
        for process in workers: process.start()
        try:
            replies = [output.get(timeout=30) for _ in workers]
            for process in workers:
                process.join(30)
                self.assertEqual(process.exitcode, 0)
        finally:
            for process in workers:
                if process.is_alive(): process.terminate()
                process.join(5)
            output.close()
        self.assertEqual(sorted(status for status, _ in replies), ['accepted', 'duplicate'])
        self.assertEqual(self.count_objects(), 2)

    def test_competing_processes_only_one_wins(self):
        ctx = get_context('spawn')
        barrier, output = ctx.Barrier(2), ctx.Queue()
        alternate = replace(self.v2, snapshot_digest='55' * 32)
        workers = [ctx.Process(target=competing_writer, args=(str(self.path), self.first, checked, payload, barrier, output))
                   for checked, payload in ((self.v2, b'second-a'), (alternate, b'second-b'))]
        for process in workers: process.start()
        try:
            replies = [output.get(timeout=30) for _ in workers]
            for process in workers:
                process.join(30)
                self.assertEqual(process.exitcode, 0)
        finally:
            for process in workers:
                if process.is_alive(): process.terminate()
                process.join(5)
            output.close()
        self.assertEqual(sorted(status for status, _ in replies), ['accepted', 'cas_mismatch'])
        winner = next(payload for status, payload in replies if status == 'accepted')
        loser = next(payload for status, payload in replies if status == 'cas_mismatch')
        current = self.store.inventory(self.first.scope, self.first.target, self.first.height)
        self.assertEqual(self.store.fetch(current.object_digest, current.size), winner)
        self.assertIsNone(self.store.fetch(sha256(loser).hexdigest(), len(loser)))
        self.assertEqual(self.count_objects(), 2)


if __name__ == '__main__': unittest.main()
