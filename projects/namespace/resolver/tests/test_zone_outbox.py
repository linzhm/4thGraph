from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from hashlib import sha256
from multiprocessing import get_context
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Lock
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'python'))
from yns_zone_outbox import ZoneOutbox

SCOPE = 'a' * 64
P1 = '1' * 32
P2 = '2' * 32
P3 = '3' * 32
CONTRACT = {'durable_idempotency': True, 'exclusive_scope_writer': True}


def intent(value='192.0.2.1'):
    return {'authorization': {'signature': 'owner'}, 'records': [{'key': 'api', 'value': value}],
            'zone_root': 'b' * 64, 'not_before': 1000, 'not_after': 1010, 'ttl': 5,
            'context': {'outpoint': 'test:0'}, 'policy_value': 'policy', 'owner_hash160': 'c' * 40}


def approved(*_args):
    return True


def enqueue_in_process(path, index):
    try:
        ZoneOutbox(path).enqueue(SCOPE, f'{index:032x}', intent(), ['source'], authorize=approved)
        return True
    except ValueError:
        return False


class DurableSigner:
    def __init__(self):
        self.values = {}
        self.lock = Lock()
        self.crash_after_commit = False

    def __call__(self, scope, publication_id, value):
        with self.lock:
            key = scope, publication_id
            if key not in self.values:
                self.values[key] = {'sequence': len(self.values) + 1, 'zone_root': value['zone_root']}
            result = self.values[key]
            if self.crash_after_commit:
                self.crash_after_commit = False
                raise RuntimeError('injected signer interruption')
            return result.copy()


class OutboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'outbox.db'
        self.outbox = ZoneOutbox.create(self.path)
        self.signer = DurableSigner()

    def enqueue(self, publication=P1, value=None, destinations=('source', 'mirror')):
        self.outbox.enqueue(SCOPE, publication, value or intent(), destinations, authorize=approved)

    def prepare(self, publication=P1, box=None):
        return (box or self.outbox).prepare(SCOPE, publication, signer_contract=CONTRACT, authorize=approved, sign=self.signer, verify=approved)

    def receipt(self, destination, archive):
        return {'status': 'accepted', 'reference': {'object_digest': sha256(archive).hexdigest(), 'size': len(archive)}}

    def deliver(self, sender, publication=P1, destination='source', **kwargs):
        return self.outbox.deliver(SCOPE, publication, destination, authorize=kwargs.get('authorize', approved),
                                   verify=kwargs.get('verify', approved), send=sender,
                                   verify_receipt=kwargs.get('verify_receipt', approved))

    def test_recovery_after_intent_and_signer_commit(self):
        self.enqueue()
        self.assertEqual({row['prepared'] for row in self.outbox.pending()['items']}, {False})
        self.signer.crash_after_commit = True
        with self.assertRaises(RuntimeError): self.prepare()
        raw = self.prepare(box=ZoneOutbox(self.path))
        self.assertEqual({row['prepared'] for row in self.outbox.pending()['items']}, {True})
        self.assertEqual(raw, self.prepare())
        self.assertEqual(len(self.signer.values), 1)

    def test_immutable_id_and_destination(self):
        self.enqueue()
        self.enqueue()
        with self.assertRaises(ValueError): self.enqueue(value=intent('192.0.2.2'))
        with self.assertRaises(ValueError): self.enqueue(destinations=('source',))
        self.prepare()
        self.enqueue(P2, intent('192.0.2.2'))
        self.assertNotEqual(self.prepare(), self.prepare(P2))
        self.enqueue(P3)
        self.assertNotEqual(self.prepare(), self.prepare(P3))

    def test_lost_ack_retries_same_bytes(self):
        self.enqueue()
        archive = self.prepare()
        sent = []
        def lost(destination, raw):
            sent.append(raw)
            raise OSError('response lost after remote accept')
        with self.assertRaises(OSError): self.deliver(lost)
        def duplicate(destination, raw):
            sent.append(raw)
            return self.receipt(destination, raw) | {'status': 'duplicate'}
        self.assertEqual(self.deliver(duplicate), 'delivered')
        self.assertEqual(sent, [archive, archive])
        self.assertEqual([row['destination'] for row in self.outbox.pending()['items']], ['mirror'])
        self.deliver(lambda *_: self.fail('completed publication must not be resent'))

    def test_reject_invalid_or_untrusted_receipt_and_stale_authority(self):
        self.enqueue()
        self.prepare()
        for status, digest, size in [('rollback', 'a'*64, 3), ('accepted', 'a'*64, 3)]:
            with self.assertRaises(ValueError):
                self.deliver(lambda *_: {'status': status, 'reference': {'object_digest': digest, 'size': size}})
        with self.assertRaises(ValueError): self.deliver(self.receipt, verify_receipt=lambda *_: False)
        with self.assertRaises(ValueError): self.deliver(self.receipt, authorize=lambda *_: False)
        self.assertEqual(self.deliver(self.receipt), 'delivered')

    def test_callback_mutation_does_not_change_committed_intent(self):
        value = intent()
        self.outbox.enqueue(SCOPE, P1, value, ['source'], authorize=lambda _, v: (v.clear() or True))
        self.prepare()
        self.assertEqual(value['records'][0]['value'], '192.0.2.1')

    def test_parallel_same_publication(self):
        self.enqueue()
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _: self.prepare(), range(12)))
        self.assertEqual(len(set(results)), 1)
        self.assertEqual(len(self.signer.values), 1)

    def test_order_survives_restart_and_concurrent_enqueue(self):
        # IDs sort in reverse order: they must never dictate operation order.
        first, second = 'f' * 32, '0' * 32
        self.enqueue(first)
        with self.assertRaises(ValueError):
            ZoneOutbox(self.path).enqueue(SCOPE, second, intent('192.0.2.2'), ['source'], authorize=approved)
        self.signer.crash_after_commit = True
        with self.assertRaises(RuntimeError): self.prepare(first)
        with self.assertRaises(ValueError):
            self.enqueue(second, intent('192.0.2.2'))
        self.prepare(first, box=ZoneOutbox(self.path))
        self.enqueue(second, intent('192.0.2.2'))
        self.assertIn(b'"sequence":2', self.prepare(second))

    def test_parallel_distinct_intents_only_one_can_be_pending(self):
        def enqueue_one(i):
            try:
                self.outbox.enqueue(SCOPE, f'{i:032x}', intent(), ['source'], authorize=approved)
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=6) as pool:
            successes = list(pool.map(enqueue_one, range(12)))
        self.assertEqual(sum(successes), 1)
        self.assertEqual(len(self.outbox.pending()['items']), 1)

    def test_processes_cannot_enqueue_two_unsigned_operations(self):
        with ProcessPoolExecutor(3, mp_context=get_context('spawn')) as pool:
            results = list(pool.map(enqueue_in_process, [str(self.path)] * 8, range(8)))
        self.assertEqual(sum(results), 1)
        self.assertEqual(len(ZoneOutbox(self.path).pending()['items']), 1)

    def test_unprepared_and_corrupt_data_fail_closed(self):
        self.enqueue()
        with self.assertRaises(ValueError): self.deliver(self.receipt)
        self.prepare()
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE publications SET archive_digest=?", ('0' * 64,))
        with self.assertRaises(ValueError): self.prepare()

    def test_reject_noncanonical_json_values(self):
        with self.assertRaises(ValueError): self.enqueue(value=intent() | {'ttl': float('nan')})
        with self.assertRaises(ValueError): self.enqueue(value=intent() | {'context': {1: 'wrong'}})

    def test_unqualified_signer_rejected_before_callback(self):
        self.enqueue()
        with self.assertRaises(ValueError):
            self.outbox.prepare(SCOPE, P1, signer_contract={'durable_idempotency': True,
                                'exclusive_scope_writer': False}, authorize=approved,
                                sign=lambda *_: self.fail('must not sign'), verify=approved)


if __name__ == '__main__': unittest.main()
