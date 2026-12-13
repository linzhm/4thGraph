"""Recovery reads must be scoped, durable, bounded and non-mutating."""
from contextlib import closing
from hashlib import sha256
import json
import os
from multiprocessing import get_context
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'python'))
from yns_zone_outbox import MAX_LIST_READ_BYTES, ZoneOutbox
from yns_offchain_signer import SnapshotSigner
from test_zone_outbox import SCOPE, P1, P2, P3, CONTRACT, DurableSigner, approved, intent
import test_offchain_signer_fence as fixture
from yns_offchain_wire import sign_authorization


def deliver_then_crash(path):
    def send(_destination, archive):
        return {'status': 'accepted', 'reference': {'object_digest': sha256(archive).hexdigest(), 'size': len(archive)}}
    ZoneOutbox(path).deliver(SCOPE, P1, 'source', authorize=approved, verify=approved,
                             send=send, verify_receipt=approved)
    os._exit(73)  # Commit succeeded; acknowledgement to the outer process was lost.


class RecoveryOutboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'box.sqlite'
        self.box = ZoneOutbox.create(self.path)
        self.signer = DurableSigner()

    def queue(self, scope, publication, destinations=('source', 'mirror')):
        self.box.enqueue(scope, publication, intent(), list(destinations), authorize=approved)

    def prepare(self, scope, publication):
        return self.box.prepare(scope, publication, signer_contract=CONTRACT, authorize=approved,
                                sign=self.signer, verify=approved)

    def test_scope_keyset_includes_delivered_and_abandoned(self):
        self.queue(SCOPE, P1)
        raw = self.prepare(SCOPE, P1)
        def send(_destination, archive):
            return {'status': 'accepted', 'reference': {'object_digest': sha256(archive).hexdigest(), 'size': len(archive)}}
        self.box.deliver(SCOPE, P1, 'source', authorize=approved, verify=approved, send=send, verify_receipt=approved)
        self.queue(SCOPE, P2)
        def fence(scope, operation, _intent):
            return {'scope': scope, 'publication_id': operation, 'signed_sequence': None}
        self.box.cancel(SCOPE, P2, authenticate=approved, fence=fence, verify_fence=approved)
        self.queue(SCOPE, P3)
        other_scope = 'b' * 64
        self.queue(other_scope, '0' * 32)
        restarted = ZoneOutbox(self.path)
        page = restarted.list_scope(SCOPE, limit=1)
        self.assertEqual(page['next_cursor'], P1)
        self.assertEqual(page['items'][0], {'scope': SCOPE, 'publication_id': P1, 'state': 'ready',
            'prepared': True, 'destinations': [{'destination': 'mirror', 'delivered': False},
                                                {'destination': 'source', 'delivered': True}]})
        self.assertEqual(restarted.operation(SCOPE, P1), page['items'][0])
        self.assertEqual(restarted.read_archive(SCOPE, P1), raw)
        second = restarted.list_scope(SCOPE, cursor=page['next_cursor'], limit=1)
        self.assertEqual((second['items'][0]['state'], second['next_cursor']), ('abandoned', P2))
        third = restarted.list_scope(SCOPE, cursor=second['next_cursor'], limit=1)
        self.assertEqual((third['items'][0]['publication_id'], third['items'][0]['state'], third['next_cursor']),
                         (P3, 'queued', None))
        self.assertIsNone(restarted.read_archive(SCOPE, P3))
        self.assertEqual(restarted.list_scope(other_scope)['items'][0]['publication_id'], '0' * 32)
        self.assertEqual(restarted.list_scope('c' * 64), {'items': [], 'next_cursor': None})
        with self.assertRaises(KeyError): restarted.operation(other_scope, P1)
        with self.assertRaises(KeyError): restarted.read_archive(other_scope, P1)

    def test_bad_arguments_missing_database_and_legacy_intent(self):
        self.queue(SCOPE, P1)
        self.assertNotIn('baseline', self.box.read_intent(SCOPE, P1))
        self.assertEqual(self.box.list_scope(SCOPE)['items'][0]['publication_id'], P1)
        for kwargs in ({'limit': True}, {'limit': 0}, {'limit': 51}, {'limit': 1.0},
                       {'cursor': ''}, {'cursor': 'F' * 32}, {'cursor': '1' * 31}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError): self.box.list_scope(SCOPE, **kwargs)
        for scope in ('a' * 63, 'A' * 64, None):
            with self.subTest(scope=scope), self.assertRaises(ValueError): self.box.list_scope(scope)
        missing = Path(self.tmp.name) / 'missing.sqlite'
        with self.assertRaises(FileNotFoundError): ZoneOutbox(missing).list_scope(SCOPE)
        with self.assertRaises(FileNotFoundError): ZoneOutbox(missing).operation(SCOPE, P1)
        with self.assertRaises(FileNotFoundError): ZoneOutbox(missing).read_archive(SCOPE, P1)
        self.assertFalse(missing.exists())
        with self.assertRaises(KeyError): self.box.operation(SCOPE, P2)

    def test_empty_legacy_outbox_is_not_misreported_as_empty(self):
        old = Path(self.tmp.name) / 'old.sqlite'
        with closing(sqlite3.connect(old)) as db:
            db.executescript("CREATE TABLE publications (scope TEXT, publication_id TEXT, intent BLOB, "
                             "intent_digest TEXT, archive BLOB, archive_digest TEXT, archive_size INTEGER);"
                             "CREATE TABLE deliveries (scope TEXT, publication_id TEXT, destination TEXT, delivered INTEGER);")
        before = old.read_bytes()
        legacy = ZoneOutbox(old)
        with self.assertRaises(sqlite3.OperationalError): legacy.list_scope(SCOPE)
        with self.assertRaises(sqlite3.OperationalError): legacy.operation(SCOPE, P1)
        with self.assertRaises(sqlite3.OperationalError): legacy.read_archive(SCOPE, P1)
        self.assertEqual(old.read_bytes(), before)

    def test_byte_budget_paginates_without_omission(self):
        large = intent()
        large['authorization'] = {'signature': 'x' * 1_200_000}
        for publication in (P1, P2):
            self.box.enqueue(SCOPE, publication, large, ['source'], authorize=approved)
            self.prepare(SCOPE, publication)
        self.queue(SCOPE, P3)
        first = self.box.list_scope(SCOPE, limit=20)
        self.assertEqual(([item['publication_id'] for item in first['items']], first['next_cursor']), ([P1], P1))
        second = self.box.list_scope(SCOPE, cursor=first['next_cursor'], limit=20)
        self.assertEqual(([item['publication_id'] for item in second['items']], second['next_cursor']), ([P2, P3], None))

    def test_single_oversized_item_returns_unverified_metadata_and_cursor(self):
        large = intent()
        large['authorization'] = {'signature': 'x' * MAX_LIST_READ_BYTES}
        self.box.enqueue(SCOPE, P1, large, ['source'], authorize=approved)
        self.prepare(SCOPE, P1)
        self.queue(SCOPE, P2)
        with patch.object(ZoneOutbox, '_operation_from_db', side_effect=AssertionError('must not read oversized data')):
            first = self.box.list_scope(SCOPE, limit=1)
        self.assertEqual(first['next_cursor'], P1)
        metadata = first['items'][0]
        self.assertEqual(set(metadata), {'scope', 'publication_id', 'metadata_only', 'intent_size', 'archive_size'})
        self.assertEqual((metadata['scope'], metadata['publication_id'], metadata['metadata_only']), (SCOPE, P1, True))
        self.assertGreater(metadata['intent_size'], MAX_LIST_READ_BYTES)
        self.assertGreater(metadata['archive_size'], 0)
        self.assertEqual(self.box.operation(SCOPE, P1)['publication_id'], P1)
        self.assertEqual(self.box.list_scope(SCOPE, cursor=first['next_cursor'])['items'][0]['publication_id'], P2)
        combined = self.box.list_scope(SCOPE)
        self.assertEqual([item['publication_id'] for item in combined['items']], [P1, P2])
        self.assertIsNone(combined['next_cursor'])
        # Metadata alone has not authenticated even the digest.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE publications SET intent_digest=? WHERE scope=? AND publication_id=?", ('f'*64, SCOPE, P1))
        self.assertTrue(self.box.list_scope(SCOPE, limit=1)['items'][0]['metadata_only'])
        with self.assertRaisesRegex(ValueError, 'intent is corrupt'): self.box.operation(SCOPE, P1)

    def test_corrupt_intent_archive_or_delivery_never_listed(self):
        self.queue(SCOPE, P1)
        self.prepare(SCOPE, P1)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE publications SET intent_digest=? WHERE scope=? AND publication_id=?", ('f'*64, SCOPE, P1))
        with self.assertRaisesRegex(ValueError, 'intent is corrupt'): self.box.list_scope(SCOPE)
        with self.assertRaisesRegex(ValueError, 'intent is corrupt'): self.box.operation(SCOPE, P1)
        with self.assertRaisesRegex(ValueError, 'intent is corrupt'): self.box.read_archive(SCOPE, P1)

    def test_signing_and_canceling_remain_visible(self):
        self.queue(SCOPE, P1)
        def broken_sign(*_): raise OSError('signer response lost')
        with self.assertRaises(OSError):
            self.box.prepare(SCOPE, P1, signer_contract=CONTRACT, authorize=approved,
                             sign=broken_sign, verify=approved)
        self.assertEqual(self.box.list_scope(SCOPE)['items'][0]['state'], 'signing')
        def broken_fence(*_): raise OSError('fence response lost')
        with self.assertRaises(OSError):
            self.box.cancel(SCOPE, P1, authenticate=approved, fence=broken_fence, verify_fence=approved)
        self.assertEqual(self.box.operation(SCOPE, P1)['state'], 'canceling')

    def test_corrupt_delivery_flag_is_rejected(self):
        self.queue(SCOPE, P1)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('PRAGMA ignore_check_constraints=ON')
            db.execute("UPDATE deliveries SET delivered=2 WHERE scope=? AND publication_id=?", (SCOPE, P1))
        with self.assertRaisesRegex(ValueError, 'delivery state'): self.box.list_scope(SCOPE)

    def test_read_does_not_mutate_and_lost_response_is_recoverable(self):
        self.queue(SCOPE, P1, ('source',))
        raw = self.prepare(SCOPE, P1)
        process = get_context('spawn').Process(target=deliver_then_crash, args=(str(self.path),))
        process.start()
        process.join(15)
        if process.is_alive():
            process.terminate()
            process.join(5)
            self.fail('delivery process did not finish')
        self.assertEqual(process.exitcode, 73)
        box = ZoneOutbox(self.path)
        before = self.path.read_bytes()
        entry = box.operation(SCOPE, P1)
        self.assertEqual(entry['destinations'], [{'destination': 'source', 'delivered': True}])
        self.assertEqual(box.read_archive(SCOPE, P1), raw)
        self.assertEqual(box.list_scope(SCOPE)['items'], [entry])
        self.assertEqual(self.path.read_bytes(), before)


class RecoveryFenceReadTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture.SnapshotSignerFenceTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.signer = self.case.signer
        self.selected = {key: self.case.fields[key] for key in
                         ('policy_value', 'context', 'owner_hash160', 'authorization', 'publication_id')}
        self.selected['agent_key'] = self.case.agent

    def read(self, signer=None, **overrides):
        return (signer or self.signer).lookup_fence(**(self.selected | overrides))

    def test_missing_is_read_only_and_signed_fence_recovers(self):
        before = self.case.path.read_bytes()
        self.assertIsNone(self.read())
        self.assertEqual(self.case.path.read_bytes(), before)
        self.case.prepare()
        receipt = self.case.fence()
        self.assertEqual(receipt['signed_sequence'], 1)
        before = self.case.path.read_bytes()
        self.assertEqual(self.read(signer=SnapshotSigner(self.case.path)), receipt)
        self.assertEqual(self.case.path.read_bytes(), before)

    def test_unsigned_fence_and_authorization_scope_isolation(self):
        receipt = self.case.fence()
        self.assertIsNone(receipt['signed_sequence'])
        self.assertEqual(self.read(), receipt)
        with self.assertRaisesRegex(ValueError, 'authorized Zone signer'):
            self.read(agent_key=fixture._key(3))
        with self.assertRaises(ValueError):
            self.read(authorization=self.case.authorization | {'signature': 'aa'*20})
        other_context = self.case.context | {'outpoint': {'txid':'04'*32, 'vout':0}}
        other_auth = sign_authorization(self.case.policy, other_context, self.case.owner)
        self.assertIsNone(self.read(context=other_context, authorization=other_auth))
        self.assertIsNone(self.read(publication_id='02'*16))
        with self.assertRaises(ValueError): self.read(publication_id='01')

    def test_missing_or_old_database_is_never_created_or_migrated(self):
        missing = self.case.path.parent / 'missing.sqlite'
        with self.assertRaises(FileNotFoundError): self.read(signer=SnapshotSigner(missing))
        self.assertFalse(missing.exists())
        legacy = self.case.path.parent / 'legacy.sqlite'
        with closing(sqlite3.connect(legacy)) as db:
            db.execute('CREATE TABLE signed_zone_publications (scope BLOB, publication_id BLOB, sequence INTEGER)')
        before = legacy.read_bytes()
        with self.assertRaises(sqlite3.OperationalError): self.read(signer=SnapshotSigner(legacy))
        self.assertEqual(legacy.read_bytes(), before)

    def test_empty_incomplete_signer_is_not_reported_as_no_fence(self):
        partial = self.case.path.parent / 'partial.sqlite'
        with closing(sqlite3.connect(partial)) as db:
            db.execute('CREATE TABLE signed_zone_fences (scope BLOB, publication_id BLOB, signed_sequence INTEGER)')
        before = partial.read_bytes()
        with self.assertRaises(sqlite3.OperationalError): self.read(signer=SnapshotSigner(partial))
        self.assertEqual(partial.read_bytes(), before)

    def test_inconsistent_fence_is_rejected(self):
        self.case.prepare()
        self.case.fence()
        with closing(sqlite3.connect(self.case.path)) as db, db:
            db.execute('UPDATE signed_zone_fences SET signed_sequence=2')
        with self.assertRaisesRegex(ValueError, 'disagrees'): self.read()


if __name__ == '__main__': unittest.main()
