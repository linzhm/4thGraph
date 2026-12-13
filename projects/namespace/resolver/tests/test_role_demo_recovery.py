"""Recovery API for a fixed local fixture; SMT/transport remain test doubles."""
from pathlib import Path
import json
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
import test_role_demo_update as fixtures
from yns_offchain_wire import sign_authorization
class RecoveryTests(unittest.TestCase):
    setUp = fixtures.DemoUpdateTests.setUp
    backend = fixtures.DemoUpdateTests.backend
    send = fixtures.DemoUpdateTests.send
    make_updater = fixtures.DemoUpdateTests.make_updater
    other_archive = fixtures.DemoUpdateTests.other_archive

    def test_unconfirmed_preview_and_worker_restart(self):
        preview = self.updater.preview('192.0.2.58')
        listing = self.updater.list_operations()
        self.assertEqual(listing['items'], [])
        self.assertEqual(listing['previews'][0]['publication_id'], preview['publication_id'])
        detail = self.updater.inspect_operation(preview['publication_id'])
        self.assertEqual(detail['status'], 'preview')
        self.assertEqual(detail['intent']['records'][0]['value'], '192.0.2.58')
        restarted = self.make_updater()
        self.assertEqual(restarted.list_operations()['previews'], [])
        with self.assertRaises(ValueError): restarted.inspect_operation(preview['publication_id'])

    def test_delivered_survives_restart_and_source_advance_is_not_current(self):
        first = self.updater.preview('192.0.2.58')
        published = self.updater.confirm(first['publication_id'])
        restarted = self.make_updater()
        listed = restarted.list_operations()
        self.assertEqual(listed['items'][0]['publication_id'], first['publication_id'])
        self.assertTrue(listed['items'][0]['destinations'][0]['delivered'])
        detail = restarted.inspect_operation(first['publication_id'])
        self.assertEqual((detail['state'], detail['source_check']), ('ready', 'matches_archive'))
        self.assertEqual(detail['archive_digest'], published['reference']['object_digest'])
        self.assertEqual(restarted.confirm(first['publication_id']), published)
        second = restarted.preview('192.0.2.59')
        restarted.confirm(second['publication_id'])
        prior = restarted.inspect_operation(first['publication_id'])
        self.assertTrue(prior['destinations'][0]['delivered'])
        self.assertEqual(prior['source_check'], 'different')
        with self.assertRaises(ValueError): restarted.confirm(first['publication_id'])
        with self.assertRaises(ValueError): restarted.cancel(first['publication_id'])

    def test_scope_isolation_and_bounded_pages(self):
        first = self.updater.preview('192.0.2.58')
        self.updater.confirm(first['publication_id'])
        intent = self.outbox.read_intent(self.updater.scope, first['publication_id'])
        intent.pop('baseline')
        self.outbox.enqueue('bb'*32, 'aa'*16, intent, ['source'], authorize=lambda *_: True)
        result = self.updater.list_operations(limit=1)
        self.assertTrue(all(item['scope'] == self.updater.scope for item in result['items']))
        with self.assertRaises((ValueError, KeyError)):
            self.updater.inspect_operation('aa'*16)
        with self.assertRaises(ValueError): self.updater.list_operations(limit=0)

    def test_cancel_enqueued_before_signature(self):
        preview = self.updater.preview('192.0.2.58')
        saved = self.updater.previews[preview['publication_id']]
        self.outbox.enqueue(self.updater.scope, preview['publication_id'], saved['intent'], ['source'],
                            authorize=self.updater._authorize, baseline=saved['baseline'] | {'source': 'source'})
        self.assertEqual(self.updater.list_operations()['previews'], [])
        self.assertIsNone(self.updater.cancel(preview['publication_id'])['signed_sequence'])
        resumed = self.make_updater()
        detail = resumed.inspect_operation(preview['publication_id'])
        self.assertEqual((detail['state'], detail['fence_status'], detail['signed_sequence']),
                         ('abandoned', 'verified', None))
        with self.assertRaises(ValueError): self.updater.confirm(preview['publication_id'])
        self.assertEqual(self.updater.preview('192.0.2.59')['status'], 'preview')

    def test_fence_response_lost_recovers_with_committed_signature(self):
        preview = self.updater.preview('192.0.2.58')
        original = self.updater._sign
        def interrupted(*args):
            original(*args)
            raise OSError('signer committed')
        with patch.object(self.updater, '_sign', side_effect=interrupted):
            with self.assertRaises(OSError): self.updater.confirm(preview['publication_id'])
        with patch.object(self.signer, 'lookup_fence', side_effect=OSError('fence response lost')):
            with self.assertRaises(OSError): self.updater.cancel(preview['publication_id'])
        resumed = self.make_updater()
        self.assertEqual(resumed.inspect_operation(preview['publication_id'])['state'], 'canceling')
        receipt = resumed.cancel(preview['publication_id'])
        self.assertEqual(receipt['signed_sequence'], 2)
        detail = self.make_updater().inspect_operation(preview['publication_id'])
        self.assertEqual((detail['state'], detail['fence_status'], detail['signed_sequence']),
                         ('abandoned', 'verified', 2))
        with self.assertRaisesRegex(ValueError, 'signer head differs'):
            resumed.preview('192.0.2.59')

    def test_abandoned_receipt_never_treats_missing_or_mismatched_signer_as_unsigned(self):
        preview = self.updater.preview('192.0.2.58')
        saved = self.updater.previews[preview['publication_id']]
        self.outbox.enqueue(self.updater.scope, preview['publication_id'], saved['intent'], ['source'],
                            authorize=self.updater._authorize, baseline=saved['baseline'] | {'source': 'source'})
        self.updater.cancel(preview['publication_id'])
        for answer, expected in ((None, 'mismatch'), ({'scope': '00'*32}, 'mismatch')):
            with patch.object(self.signer, 'lookup_fence', return_value=answer):
                detail = self.make_updater().inspect_operation(preview['publication_id'])
                self.assertEqual(detail['fence_status'], expected)
                self.assertNotIn('signed_sequence', detail)
        with patch.object(self.signer, 'lookup_fence', side_effect=sqlite3.DatabaseError('corrupt')):
            detail = self.make_updater().inspect_operation(preview['publication_id'])
            self.assertEqual(detail['fence_status'], 'unavailable')
            self.assertNotIn('signed_sequence', detail)
        with sqlite3.connect(self.work/'outbox.db') as db:
            db.execute("UPDATE publications SET fence_receipt=? WHERE publication_id=?", (b'{}', preview['publication_id']))
        with self.assertRaises(ValueError): self.make_updater().inspect_operation(preview['publication_id'])

    def test_repeated_cancel_requires_live_matching_signer_fence(self):
        preview = self.updater.preview('192.0.2.58')
        saved = self.updater.previews[preview['publication_id']]
        self.outbox.enqueue(self.updater.scope, preview['publication_id'], saved['intent'], ['source'],
                            authorize=self.updater._authorize, baseline=saved['baseline'] | {'source': 'source'})
        first = self.updater.cancel(preview['publication_id'])
        self.assertIsNone(first['signed_sequence'])
        self.assertEqual(self.make_updater().cancel(preview['publication_id']), first)
        with sqlite3.connect(self.work/'signer.db') as db:
            db.execute('DELETE FROM signed_zone_fences WHERE scope=? AND publication_id=?',
                       (bytes.fromhex(self.updater.scope), bytes.fromhex(preview['publication_id'])))
        resumed = self.make_updater()
        self.assertEqual(resumed.inspect_operation(preview['publication_id'])['fence_status'], 'mismatch')
        with self.assertRaisesRegex(ValueError, 'unable to confirm signer fence'):
            resumed.cancel(preview['publication_id'])
        with patch.object(self.signer, 'lookup_fence', side_effect=sqlite3.DatabaseError('unavailable')):
            with self.assertRaisesRegex(ValueError, 'unable to confirm signer fence'):
                resumed.cancel(preview['publication_id'])

    def test_reissued_equivalent_authorization_can_recover_and_cancel(self):
        first = self.updater.preview('192.0.2.58')
        published = self.updater.confirm(first['publication_id'])
        reissued = sign_authorization(self.policy, self.context, self.owner)
        self.assertNotEqual(reissued, self.auth)
        restarted = self.make_updater()
        restarted.authorization = reissued
        self.assertEqual(restarted.inspect_operation(first['publication_id'])['source_check'], 'matches_archive')
        self.assertEqual(restarted.confirm(first['publication_id']), published)
        second = restarted.preview('192.0.2.59')
        saved = restarted.previews[second['publication_id']]
        self.outbox.enqueue(restarted.scope, second['publication_id'], saved['intent'], ['source'],
                            authorize=restarted._authorize, baseline=saved['baseline'] | {'source': 'source'})
        self.assertIsNone(restarted.cancel(second['publication_id'])['signed_sequence'])
        self.assertEqual(restarted.inspect_operation(second['publication_id'])['fence_status'], 'verified')

    def test_expired_archive_is_inspectable_but_not_current(self):
        first = self.updater.preview('192.0.2.58')
        self.updater.confirm(first['publication_id'])
        self.updater.time = {'time_low': 130, 'time_high': 130}
        detail = self.updater.inspect_operation(first['publication_id'])
        self.assertEqual(detail['archive_time'], 'expired')
        self.assertEqual(detail['source_check'], 'unavailable')

    def test_process_dies_after_sign_commit_then_fence_recovers(self):
        preview = self.updater.preview('192.0.2.58')
        def interrupted(scope, operation, intent):
            code = '''
import json, os, sys
from cryptography.hazmat.primitives.asymmetric import ec
request = json.load(sys.stdin)
sys.path.insert(0, request['python_dir'])
from yns_offchain_signer import SnapshotSigner
intent = request['intent']
SnapshotSigner(request['path']).prepare(
    intent['policy_value'], intent['context'], intent['owner_hash160'], intent['authorization'],
    publication_id=request['operation'], zone_root=intent['zone_root'], not_before=intent['not_before'],
    not_after=intent['not_after'], ttl=intent['ttl'], agent_key=ec.derive_private_key(2, ec.SECP256K1()),
    time_low=111, time_high=112,
    baseline={key: intent['baseline'][key] for key in ('scope', 'sequence', 'snapshot_digest')})
os._exit(17)
'''
            request = {'python_dir': str(ROOT / 'python'), 'path': str(self.work/'signer.db'),
                       'operation': operation, 'intent': intent}
            process = subprocess.run([sys.executable, '-c', code], input=json.dumps(request), text=True,
                                     capture_output=True, timeout=10, check=False)
            if process.returncode != 17:
                raise RuntimeError('test signer did not commit and exit: ' + process.stderr[-500:])
            raise OSError('requester died after signer commit')
        with patch.object(self.updater, '_sign', side_effect=interrupted):
            with self.assertRaises(OSError): self.updater.confirm(preview['publication_id'])
        resumed = self.make_updater()
        item = resumed.inspect_operation(preview['publication_id'])
        self.assertEqual(item['state'], 'signing')
        self.assertEqual(resumed.cancel(preview['publication_id'])['signed_sequence'], 2)
        self.assertEqual(resumed.inspect_operation(preview['publication_id'])['state'], 'abandoned')


if __name__ == '__main__': unittest.main()
