"""Supersession against real signer and local store; SMT/transport are fixtures."""
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
import json
from multiprocessing import get_context
from pathlib import Path
import sqlite3
import sys
from threading import Event
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
import test_role_demo_update as fixtures
from bsv_offchain_resolution import check_archive
from yns_offchain_wire import sign_snapshot


def yes(*_args): return True


class SupersessionTests(unittest.TestCase):
    setUp = fixtures.DemoUpdateTests.setUp
    backend = fixtures.DemoUpdateTests.backend
    send = fixtures.DemoUpdateTests.send
    make_updater = fixtures.DemoUpdateTests.make_updater
    other_archive = fixtures.DemoUpdateTests.other_archive

    def prepare_originals(self):
        first = self.updater.preview('192.0.2.58')
        second = self.updater.preview('192.0.2.59')
        def unrestricted(scope, operation, intent):
            return self.signer.prepare(intent['policy_value'], intent['context'], intent['owner_hash160'],
                intent['authorization'], publication_id=operation, zone_root=intent['zone_root'],
                not_before=intent['not_before'], not_after=intent['not_after'], ttl=intent['ttl'],
                agent_key=self.agent, time_low=111, time_high=112)
        contract = {'durable_idempotency': True, 'exclusive_scope_writer': True}
        for preview in (first, second):
            saved = self.updater.previews[preview['publication_id']]
            self.outbox.enqueue(self.updater.scope, preview['publication_id'], saved['intent'], ['source'],
                                authorize=self.updater._authorize, baseline=saved['baseline'] | {'source': 'source'})
            self.outbox.prepare(self.updater.scope, preview['publication_id'], signer_contract=contract,
                                authorize=self.updater._authorize, sign=unrestricted, verify=self.updater._verify)
        return first['publication_id'], second['publication_id']

    def newer(self):
        archive = self.other_archive('192.0.2.99')
        self.assertEqual(self.source.run('import', {'archive': archive})['status'], 'accepted')
        ref, raw, _, _ = self.updater._read('source')
        return raw, {'destination': 'source', 'reference': json.loads(ref.encode()),
                     'time_low': 111, 'time_high': 112, 'receipt': {'channel': 'fixture-local'}}

    def verify_old(self, scope, intent, raw):
        return check_archive(self.wasm, self.head, **json.loads(raw), time_low=111, time_high=112)

    def verify_new(self, scope, intent, raw, observation):
        return check_archive(self.wasm, self.head, **json.loads(raw), time_low=observation['time_low'],
                             time_high=observation['time_high'])

    def authenticate(self, destination, observation, raw):
        ref, observed, _, _ = self.updater._read(destination)
        return destination == 'source' and json.loads(ref.encode()) == observation['reference'] and observed == raw

    def observe(self, publication_id, raw, observation, **overrides):
        return self.outbox.observe_supersession(self.updater.scope, publication_id, 'source', raw, observation,
            verify_old=overrides.get('verify_old', self.verify_old), verify_new=overrides.get('verify_new', self.verify_new),
            authenticate_target=overrides.get('authenticate_target', self.authenticate))

    def test_deduplicated_evidence_and_delivered_history(self):
        first, second = self.prepare_originals()
        # Record a genuine acknowledged earlier delivery independently.
        def send(_dest, raw):
            saved = self.outbox.read_intent(self.updater.scope, first)['baseline']
            from bsv_signed_zone_store import ArchiveRef
            baseline = ArchiveRef(**{k: v for k, v in saved.items() if k != 'source'})
            return self.source.run('import', {'archive': b64encode(raw).decode(), 'baseline': json.loads(baseline.encode())})
        self.assertEqual(self.outbox.deliver(self.updater.scope, first, 'source', authorize=self.updater._authorize,
            verify=self.updater._verify, send=send, verify_receipt=lambda *_: True), 'delivered')
        raw, observation = self.newer()
        self.assertEqual(self.observe(first, raw, observation)['status'], 'observed')
        self.assertEqual(self.observe(second, raw, observation)['status'], 'observed')
        # A fresh UTC check with the same target object is idempotent; original evidence remains.
        later = observation | {'time_high': 113}
        self.assertEqual(self.observe(second, raw, later)['status'], 'already_observed')
        with sqlite3.connect(self.work/'outbox.db') as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM supersession_objects').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM supersession_observations').fetchone()[0], 2)
        prior = self.outbox.operation(self.updater.scope, first)['destinations'][0]
        self.assertTrue(prior['delivered'])
        self.assertEqual(prior['supersession']['status'], 'historical_unverified')
        self.assertFalse(self.outbox.operation(self.updater.scope, second)['destinations'][0]['delivered'])
        self.assertEqual(self.outbox.pending()['items'], [])
        proof = self.outbox.read_supersession(self.updater.scope, second, 'source')
        self.assertEqual((proof['archive'], proof['verification']), (raw, 'integrity_only'))
        self.assertEqual(self.outbox.deliver(self.updater.scope, second, 'source', authorize=self.updater._authorize,
            verify=self.updater._verify, send=lambda *_: self.fail('must not send'), verify_receipt=yes), 'superseded')

    def test_invalid_origin_view_scope_and_archive_do_not_mark(self):
        first, _ = self.prepare_originals()
        raw, observation = self.newer()
        variants = []
        other = deepcopy(observation); other['destination'] = 'mirror'; variants.append(other)
        other = deepcopy(observation); other['reference']['scope'] = 'ff'*32; variants.append(other)
        other = deepcopy(observation); other['reference']['target'] = 'ff'*32; variants.append(other)
        other = deepcopy(observation); other['reference']['height'] += 1; variants.append(other)
        other = deepcopy(observation); other['reference']['object_digest'] = 'ff'*32; variants.append(other)
        for bad in variants:
            with self.subTest(bad=bad), self.assertRaises(ValueError): self.observe(first, raw, bad)
        with self.assertRaises(ValueError): self.observe(first, raw, observation, authenticate_target=lambda *_: False)
        with self.assertRaises(ValueError): self.observe(first, raw, observation, verify_new=lambda *_: False)
        with self.assertRaises(ValueError): self.observe(first, raw + b' ', observation)
        self.assertIsNone(self.outbox.read_supersession(self.updater.scope, first, 'source'))
        self.assertEqual(len(self.outbox.pending()['items']), 2)

    def test_expired_forged_and_same_sequence_do_not_mark(self):
        first, _ = self.prepare_originals()
        raw, observation = self.newer()
        with self.assertRaises(ValueError): self.observe(first, raw, observation | {'time_low': 130, 'time_high': 130})
        tampered = json.loads(raw); tampered['snapshot']['signature'] = '00'*64
        forged = json.dumps(tampered, sort_keys=True, separators=(',', ':')).encode()
        bad = deepcopy(observation); bad['reference']['object_digest'] = sha256(forged).hexdigest(); bad['reference']['size'] = len(forged)
        with self.assertRaises(ValueError): self.observe(first, forged, bad)
        original = self.outbox.read_archive(self.updater.scope, first)
        checked = self.verify_old(self.updater.scope, {}, original)
        same = deepcopy(observation); same['reference']['sequence'] = checked['sequence']; same['reference']['snapshot_digest'] = checked['snapshot_digest']; same['reference']['object_digest'] = sha256(original).hexdigest(); same['reference']['size'] = len(original)
        with self.assertRaisesRegex(ValueError, 'strictly greater'): self.observe(first, original, same)
        self.assertIsNone(self.outbox.read_supersession(self.updater.scope, first, 'source'))

    def test_transaction_failure_rolls_back_object_and_restart_is_idempotent(self):
        first, _ = self.prepare_originals()
        raw, observation = self.newer()
        with sqlite3.connect(self.work/'outbox.db') as db:
            db.execute("CREATE TRIGGER fail_observe BEFORE INSERT ON supersession_observations "
                       "BEGIN SELECT RAISE(ABORT, 'injected failure'); END")
        with self.assertRaises(sqlite3.IntegrityError): self.observe(first, raw, observation)
        with sqlite3.connect(self.work/'outbox.db') as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM supersession_objects').fetchone()[0], 0)
            db.execute('DROP TRIGGER fail_observe')
        self.assertEqual(self.observe(first, raw, observation)['status'], 'observed')
        from yns_zone_outbox import ZoneOutbox
        self.outbox = ZoneOutbox(self.work/'outbox.db')
        self.assertEqual(self.observe(first, raw, observation)['status'], 'already_observed')
        self.assertEqual(self.outbox.read_supersession(self.updater.scope, first, 'source')['archive'], raw)

    def test_corrupt_retained_object_fails_closed(self):
        first, _ = self.prepare_originals()
        raw, observation = self.newer()
        self.observe(first, raw, observation)
        with sqlite3.connect(self.work/'outbox.db') as db:
            db.execute('UPDATE supersession_objects SET payload=?', (b'x'*len(raw),))
        with self.assertRaises(ValueError): self.outbox.read_supersession(self.updater.scope, first, 'source')
        with self.assertRaises(ValueError): self.outbox.pending()['items']
        with self.assertRaises(ValueError):
            self.outbox.deliver(self.updater.scope, first, 'source', authorize=self.updater._authorize,
                verify=self.updater._verify, send=lambda *_: self.fail('must not send'), verify_receipt=yes)
        with self.assertRaises(ValueError): self.observe(first, raw, observation)

    def test_source_rollback_does_not_resurrect_superseded_publish(self):
        first, second = self.prepare_originals()
        baseline = self.outbox.read_intent(self.updater.scope, first)['baseline']
        from bsv_signed_zone_store import ArchiveRef
        expected = ArchiveRef(**{key: value for key, value in baseline.items() if key != 'source'})
        def import_first(_destination, raw):
            return self.source.run('import', {'archive': b64encode(raw).decode(), 'baseline': json.loads(expected.encode())})
        self.assertEqual(self.outbox.deliver(self.updater.scope, first, 'source', authorize=self.updater._authorize,
            verify=self.updater._verify, send=import_first, verify_receipt=yes), 'delivered')
        with sqlite3.connect(self.source.store_path) as src, sqlite3.connect(self.work/'first-backup.db') as backup:
            src.backup(backup)
        second_raw = self.outbox.read_archive(self.updater.scope, second)
        self.assertEqual(self.source.run('import', {'archive': b64encode(second_raw).decode()})['status'], 'accepted')
        with sqlite3.connect(self.source.store_path) as src, sqlite3.connect(self.work/'second-backup.db') as backup:
            src.backup(backup)
        raw, observation = self.newer()
        self.observe(first, raw, observation)
        self.observe(second, raw, observation)
        with sqlite3.connect(self.work/'second-backup.db') as backup, sqlite3.connect(self.source.store_path) as src:
            backup.backup(src)
        self.assertEqual(self.updater.inspect_operation(second)['source_check'], 'matches_archive_historical_supersession')
        with self.assertRaisesRegex(ValueError, 'historical supersession'):
            self.updater.confirm(second)
        with sqlite3.connect(self.work/'first-backup.db') as backup, sqlite3.connect(self.source.store_path) as src:
            backup.backup(src)
        self.assertEqual(self.updater.inspect_operation(first)['source_check'], 'matches_archive_historical_supersession')
        with self.assertRaisesRegex(ValueError, 'historical supersession'):
            self.updater.confirm(first)
        self.assertTrue(self.outbox.operation(self.updater.scope, first)['destinations'][0]['delivered'])

    def test_observation_committed_during_source_readback_is_not_reported_published(self):
        first, _ = self.prepare_originals()
        baseline = self.outbox.read_intent(self.updater.scope, first)['baseline']
        from bsv_signed_zone_store import ArchiveRef
        expected = ArchiveRef(**{key: value for key, value in baseline.items() if key != 'source'})
        def import_first(_destination, raw):
            return self.source.run('import', {'archive': b64encode(raw).decode(), 'baseline': json.loads(expected.encode())})
        self.assertEqual(self.outbox.deliver(self.updater.scope, first, 'source', authorize=self.updater._authorize,
            verify=self.updater._verify, send=import_first, verify_receipt=yes), 'delivered')
        with sqlite3.connect(self.source.store_path) as src, sqlite3.connect(self.work/'backup.db') as backup:
            src.backup(backup)
        raw, observation = self.newer()
        ctx = get_context('fork')
        verified, release = ctx.Event(), ctx.Event()
        def observe_later():
            def target(destination, proof, archive):
                okay = self.authenticate(destination, proof, archive)
                verified.set()
                return okay and release.wait(10)
            self.observe(first, raw, observation, authenticate_target=target)
        process = ctx.Process(target=observe_later)
        process.start()
        try:
            self.assertTrue(verified.wait(10))
            with sqlite3.connect(self.work/'backup.db') as backup, sqlite3.connect(self.source.store_path) as src:
                backup.backup(src)
            original_read, original_deliver = self.updater._read, self.outbox.deliver
            delivered = False
            def deliver(*args, **kwargs):
                nonlocal delivered
                result = original_deliver(*args, **kwargs)
                delivered = True
                return result
            def read(origin):
                value = original_read(origin)
                if delivered and origin == 'source':
                    release.set()
                    process.join(10)
                    self.assertEqual(process.exitcode, 0)
                return value
            with patch.object(self.outbox, 'deliver', side_effect=deliver), patch.object(self.updater, '_read', side_effect=read):
                with self.assertRaisesRegex(ValueError, 'historical supersession'):
                    self.updater.confirm(first)
        finally:
            release.set()
            process.join(10)
            if process.is_alive():
                process.terminate()
                process.join()

    def test_corrupt_redundant_metadata_and_observation_fail_closed(self):
        first, _ = self.prepare_originals()
        raw, observation = self.newer()
        self.observe(first, raw, observation)
        with sqlite3.connect(self.work/'outbox.db') as db:
            db.execute('UPDATE supersession_observations SET target=?', ('ff'*32,))
        with self.assertRaises(ValueError): self.outbox.operation(self.updater.scope, first)
        with self.assertRaises(ValueError): self.outbox.read_supersession(self.updater.scope, first, 'source')
        with self.assertRaises(ValueError): self.outbox.pending()['items']
        with self.assertRaises(ValueError):
            self.outbox.deliver(self.updater.scope, first, 'source', authorize=self.updater._authorize,
                verify=self.updater._verify, send=lambda *_: self.fail('must not send'), verify_receipt=yes)

    def test_canonical_receipt_change_without_digest_update_fails_closed(self):
        first, _ = self.prepare_originals()
        raw, observation = self.newer()
        self.observe(first, raw, observation)
        changed = deepcopy(observation)
        changed['receipt'] = {'channel': 'different-but-valid-json'}
        encoded = json.dumps(changed, sort_keys=True, separators=(',', ':')).encode()
        with sqlite3.connect(self.work/'outbox.db') as db:
            db.execute('UPDATE supersession_observations SET observation=? WHERE publication_id=?', (encoded, first))
        with self.assertRaises(ValueError): self.outbox.operation(self.updater.scope, first)
        with self.assertRaises(ValueError): self.outbox.pending()
        with self.assertRaises(ValueError): self.outbox.read_supersession(self.updater.scope, first, 'source')

    def test_inflight_delivery_does_not_erase_observation_or_delivery_history(self):
        first, _ = self.prepare_originals()
        sent, release = Event(), Event()
        def delayed(_destination, raw):
            sent.set()
            if not release.wait(5): raise RuntimeError('test timeout')
            return {'status': 'accepted', 'reference': {'object_digest': sha256(raw).hexdigest(), 'size': len(raw)}}
        def deliver():
            return self.outbox.deliver(self.updater.scope, first, 'source', authorize=self.updater._authorize,
                                       verify=self.updater._verify, send=delayed, verify_receipt=yes)
        with ThreadPoolExecutor(max_workers=1) as pool:
            running = pool.submit(deliver)
            try:
                self.assertTrue(sent.wait(5))
                raw, observation = self.newer()
                self.observe(first, raw, observation)
            finally:
                release.set()
            self.assertEqual(running.result(timeout=5), 'delivered')
        entry = self.outbox.operation(self.updater.scope, first)['destinations'][0]
        self.assertTrue(entry['delivered'])
        self.assertEqual(entry['supersession']['status'], 'historical_unverified')

    def test_scanning_over_1025_superseded_rows_finds_later_pending(self):
        first, _ = self.prepare_originals()
        raw, observation = self.newer()
        self.observe(first, raw, observation)
        # Synthetic duplicate fixture rows exercise pagination, not 1025 signatures.
        with sqlite3.connect(self.work/'outbox.db') as db:
            for i in range(1025):
                operation = f'{i:032x}'
                db.execute('INSERT INTO publications SELECT scope,?,intent,intent_digest,archive,archive_digest,'
                           'archive_size,state,fence_receipt FROM publications WHERE scope=? AND publication_id=?',
                           (operation, self.updater.scope, first))
                db.execute('INSERT INTO deliveries SELECT scope,?,destination,delivered FROM deliveries '
                           'WHERE scope=? AND publication_id=?', (operation, self.updater.scope, first))
                db.execute('INSERT INTO supersession_observations SELECT scope,?,destination,original_digest,'
                           'original_sequence,object_digest,target,height,newer_sequence,newer_snapshot_digest,observation,observation_digest '
                           'FROM supersession_observations WHERE scope=? AND publication_id=?',
                           (operation, self.updater.scope, first))
            operation = 'f'*32
            db.execute('INSERT INTO publications SELECT scope,?,intent,intent_digest,archive,archive_digest,'
                       'archive_size,state,fence_receipt FROM publications WHERE scope=? AND publication_id=?',
                       (operation, self.updater.scope, first))
            db.execute('INSERT INTO deliveries SELECT scope,?,destination,delivered FROM deliveries '
                       'WHERE scope=? AND publication_id=?', (operation, self.updater.scope, first))
        cursor, found, empty_pages = None, [], 0
        while True:
            page = self.outbox.pending(cursor=cursor)
            found.extend(item['publication_id'] for item in page['items'])
            if not page['items'] and page['next_cursor'] is not None: empty_pages += 1
            cursor = page['next_cursor']
            if cursor is None: break
        self.assertGreaterEqual(empty_pages, 20)
        self.assertIn('f'*32, found)

    def test_large_valid_proof_breaks_page_at_verified_boundary(self):
        first, second = self.prepare_originals()
        self.source.max_archive_bytes = 7 * 1024 * 1024
        big = self.other_archive('X' * (4 * 1024 * 1024 + 1), publication_id='91'*16)
        self.assertEqual(self.source.run('import', {'archive': big})['status'], 'accepted')
        ref, raw1, _, _ = self.updater._read('source')
        obs1 = {'destination': 'source', 'reference': json.loads(ref.encode()),
                'time_low': 111, 'time_high': 112, 'receipt': {'channel': 'fixture'}}
        self.assertGreater(len(raw1), 4 * 1024 * 1024)
        self.observe(first, raw1, obs1)
        bigger = self.other_archive('Y' * (4 * 1024 * 1024 + 1), publication_id='92'*16)
        self.assertEqual(self.source.run('import', {'archive': bigger})['status'], 'accepted')
        ref, raw2, _, _ = self.updater._read('source')
        obs2 = {'destination': 'source', 'reference': json.loads(ref.encode()),
                'time_low': 111, 'time_high': 112, 'receipt': {'channel': 'fixture'}}
        self.observe(second, raw2, obs2)
        with patch('yns_zone_outbox.MAX_PENDING_VERIFY_BYTES', 6 * 1024 * 1024):
            page = self.outbox.pending()
            self.assertEqual(page['items'], [])
            self.assertIsNotNone(page['next_cursor'])
            last = self.outbox.pending(cursor=page['next_cursor'])
            self.assertEqual(last['items'], [])
            self.assertIsNone(last['next_cursor'])

    def test_corruption_on_next_page_is_not_skipped(self):
        first, second = self.prepare_originals()
        raw, observation = self.newer()
        self.observe(first, raw, observation)
        self.observe(second, raw, observation)
        later = sorted((first, second))[1]
        with sqlite3.connect(self.work/'outbox.db') as db:
            db.execute('UPDATE supersession_observations SET newer_sequence=? WHERE publication_id=?', (999, later))
        page = self.outbox.pending(limit=1)
        self.assertEqual(page['items'], [])
        self.assertIsNotNone(page['next_cursor'])
        with self.assertRaises(ValueError): self.outbox.pending(cursor=page['next_cursor'], limit=1)

    def test_concurrent_earlier_insert_requires_a_fresh_scan(self):
        first, second = self.prepare_originals()
        page = self.outbox.pending(limit=1)
        self.assertIsNotNone(page['next_cursor'])
        before = '0'*32
        with sqlite3.connect(self.work/'outbox.db') as db:
            db.execute('INSERT INTO publications SELECT scope,?,intent,intent_digest,archive,archive_digest,'
                       'archive_size,state,fence_receipt FROM publications WHERE scope=? AND publication_id=?',
                       (before, self.updater.scope, first))
            db.execute('INSERT INTO deliveries SELECT scope,?,destination,delivered FROM deliveries '
                       'WHERE scope=? AND publication_id=?', (before, self.updater.scope, first))
        later = self.outbox.pending(cursor=page['next_cursor'])
        self.assertNotIn(before, [item['publication_id'] for item in later['items']])
        fresh = self.outbox.pending()
        self.assertIn(before, [item['publication_id'] for item in fresh['items']])

    def test_oversized_corrupt_object_is_rejected_without_loading(self):
        first, _ = self.prepare_originals()
        raw, observation = self.newer()
        self.observe(first, raw, observation)
        from yns_zone_outbox import MAX_ARCHIVE_BYTES
        with sqlite3.connect(self.work/'outbox.db') as db:
            db.execute('UPDATE supersession_objects SET payload=zeroblob(?),size=?',
                       (MAX_ARCHIVE_BYTES + 1, MAX_ARCHIVE_BYTES + 1))
        with self.assertRaises(ValueError): self.outbox.read_supersession(self.updater.scope, first, 'source')
        with self.assertRaises(ValueError): self.outbox.pending()

    def test_dedup_rejects_oversized_existing_object_before_loading(self):
        first, second = self.prepare_originals()
        raw, observation = self.newer()
        self.observe(first, raw, observation)
        from yns_zone_outbox import MAX_ARCHIVE_BYTES
        with sqlite3.connect(self.work/'outbox.db') as db:
            db.execute('UPDATE supersession_objects SET payload=zeroblob(?),size=?',
                       (MAX_ARCHIVE_BYTES + 1, MAX_ARCHIVE_BYTES + 1))
        with self.assertRaisesRegex(ValueError, 'size or type is corrupt'):
            self.observe(second, raw, observation)
        with sqlite3.connect(self.work/'outbox.db') as db:
            count = db.execute('SELECT COUNT(*) FROM supersession_observations WHERE publication_id=?',
                               (second,)).fetchone()[0]
        self.assertEqual(count, 0)

    def test_pending_rejects_corrupt_destination_and_state(self):
        first, _ = self.prepare_originals()
        with sqlite3.connect(self.work/'outbox.db') as db:
            for value in ('', 'x' * (1024 * 1024)):
                db.execute('UPDATE deliveries SET destination=? WHERE scope=? AND publication_id=?',
                           (value, self.updater.scope, first))
                db.commit()
                with self.assertRaises(ValueError): self.outbox.pending()
                db.execute('UPDATE deliveries SET destination=? WHERE scope=? AND publication_id=?',
                           ('source', self.updater.scope, first))
                db.commit()
            db.execute('PRAGMA ignore_check_constraints=ON')
            db.execute('UPDATE publications SET state=? WHERE scope=? AND publication_id=?',
                       ('x' * (1024 * 1024), self.updater.scope, first))
            db.commit()
        with self.assertRaisesRegex(ValueError, 'state is corrupt'): self.outbox.pending()

    def test_pending_does_not_hide_invalid_delivered_or_fake_abandoned(self):
        first, _ = self.prepare_originals()
        with sqlite3.connect(self.work/'outbox.db') as db:
            db.execute('PRAGMA ignore_check_constraints=ON')
            db.execute('UPDATE deliveries SET delivered=2 WHERE scope=? AND publication_id=?',
                       (self.updater.scope, first))
            db.commit()
            with self.assertRaises(ValueError): self.outbox.pending()
            db.execute('UPDATE deliveries SET delivered=0 WHERE scope=? AND publication_id=?',
                       (self.updater.scope, first))
            db.execute("UPDATE publications SET state='abandoned' WHERE scope=? AND publication_id=?",
                       (self.updater.scope, first))
            db.commit()
        with self.assertRaises(ValueError): self.outbox.pending()


if __name__ == '__main__': unittest.main()
