"""Exercise outbox fencing with real signer state across processes."""
from multiprocessing import get_context
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'python'))
from yns_offchain_signer import SnapshotSigner
from yns_offchain_wire import (compressed_public_key, make_policy, public_key_hash160,
                               sign_authorization, verify_authorization)
from yns_zone_outbox import ZoneOutbox

CONTRACT = {'durable_idempotency': True, 'exclusive_scope_writer': True}
FIRST, SECOND = 'f'*32, '0'*32


def approve(*_args): return True


def real_sign(path, scope, operation, value):
    agent = ec.derive_private_key(2, ec.SECP256K1())
    return SnapshotSigner(path).prepare(value['policy_value'], value['context'], value['owner_hash160'],
        value['authorization'], publication_id=operation, zone_root=value['zone_root'],
        not_before=value['not_before'], not_after=value['not_after'], ttl=value['ttl'],
        agent_key=agent, time_low=111, time_high=112)


def delayed_prepare(outbox_path, signer_path, scope, started, release, result, sign_first):
    def delayed(actual_scope, operation, intent):
        if sign_first:
            value = real_sign(signer_path, actual_scope, operation, intent)
        started.set()
        if not release.wait(15): raise RuntimeError('test timed out')
        if not sign_first:
            value = real_sign(signer_path, actual_scope, operation, intent)
        return value
    try:
        ZoneOutbox(outbox_path).prepare(scope, FIRST, signer_contract=CONTRACT, authorize=approve,
                                        sign=delayed, verify=approve)
    except Exception as error:
        result.put(('error', str(error)))
    else:
        result.put(('ok', ''))


class FenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        directory = Path(self.tmp.name)
        self.outbox_path, self.signer_path = directory/'outbox.db', directory/'signer.db'
        self.outbox = ZoneOutbox.create(self.outbox_path)
        SnapshotSigner.create(self.signer_path)
        self.owner, self.agent = [ec.derive_private_key(n, ec.SECP256K1()) for n in (1, 2)]
        self.context = {'network': 'aa'*32, 'namespace_root': {'txid': '01'*32, 'vout': 0},
                        'zone': 'pay.mo', 'child_root': {'txid': '02'*32, 'vout': 0},
                        'child_round': '00'*32, 'rules': 'bb'*32, 'outpoint': {'txid': '03'*32, 'vout': 0}}
        self.policy = make_policy(agent_pubkey=compressed_public_key(self.agent), not_before=100,
                                  policy_not_after=200, max_record_lifetime=30,
                                  max_advertised_ttl=10, record_types=['A'])
        self.auth = sign_authorization(self.policy, self.context, self.owner)
        self.owner_hash = public_key_hash160(compressed_public_key(self.owner))
        self.scope = verify_authorization(self.policy, self.context, self.owner_hash, self.auth)['scope']
        self.intent = {'authorization': self.auth, 'records': [{'key': 'api', 'value': '192.0.2.1'}],
                       'zone_root': 'cc'*32, 'not_before': 110, 'not_after': 130, 'ttl': 10,
                       'context': self.context, 'policy_value': self.policy, 'owner_hash160': self.owner_hash}
        self.outbox.enqueue(self.scope, FIRST, self.intent, ['source'], authorize=approve)

    def fence(self, scope, operation, _intent):
        return SnapshotSigner(self.signer_path).fence(self.policy, self.context, self.owner_hash, self.auth,
                                                     publication_id=operation, agent_key=self.agent)

    def cancel(self, **kwargs):
        return self.outbox.cancel(self.scope, FIRST, authenticate=kwargs.get('authenticate', approve),
                                  fence=kwargs.get('fence', self.fence), verify_fence=kwargs.get('verify_fence', approve))

    def enqueue_second(self):
        self.outbox.enqueue(self.scope, SECOND, self.intent, ['source'], authorize=approve)

    def test_cancel_before_sign_and_replay(self):
        receipt = self.cancel()
        self.assertIsNone(receipt['signed_sequence'])
        self.assertEqual(self.outbox.status(self.scope, FIRST)['state'], 'abandoned')
        self.assertEqual(self.cancel(), receipt)
        with self.assertRaises(ValueError): real_sign(self.signer_path, self.scope, FIRST, self.intent)
        with self.assertRaisesRegex(ValueError, 'canceling or abandoned'):
            self.outbox.enqueue(self.scope, FIRST, self.intent, ['source'], authorize=approve)
        self.enqueue_second()
        self.assertEqual(real_sign(self.signer_path, self.scope, SECOND, self.intent)['body']['sequence'], 1)

    def test_interrupted_after_signer_fence_stays_blocked_then_recovers(self):
        def interrupted(*args):
            self.fence(*args)
            raise OSError('lost fence response')
        with self.assertRaises(OSError): self.cancel(fence=interrupted)
        resumed = ZoneOutbox(self.outbox_path)
        self.assertEqual(resumed.status(self.scope, FIRST)['state'], 'canceling')
        self.assertEqual(resumed.pending()['items'][0]['state'], 'canceling')
        with self.assertRaisesRegex(ValueError, 'canceling or abandoned'):
            self.outbox.enqueue(self.scope, FIRST, self.intent, ['source'], authorize=approve)
        with self.assertRaises(ValueError): self.enqueue_second()
        with self.assertRaises(ValueError): self.cancel(verify_fence=lambda *_: False)
        self.assertEqual(self.outbox.status(self.scope, FIRST)['state'], 'canceling')
        self.assertIsNone(resumed.cancel(self.scope, FIRST, authenticate=approve, fence=self.fence,
                                         verify_fence=approve)['signed_sequence'])
        self.enqueue_second()

    def test_cancel_authentication_and_receipt_binding(self):
        with self.assertRaises(ValueError): self.cancel(authenticate=lambda *_: False)
        self.assertEqual(self.outbox.status(self.scope, FIRST)['state'], 'queued')
        with self.assertRaises(ValueError):
            self.cancel(fence=lambda *_: {'scope': '0'*64, 'publication_id': FIRST, 'signed_sequence': None})
        self.assertEqual(self.outbox.status(self.scope, FIRST)['state'], 'canceling')
        with self.assertRaises(ValueError): self.enqueue_second()
        self.assertIsNone(self.cancel()['signed_sequence'])

    def test_prepared_archive_cannot_be_canceled(self):
        self.outbox.prepare(self.scope, FIRST, signer_contract=CONTRACT, authorize=approve,
                            sign=lambda *args: real_sign(self.signer_path, *args), verify=approve)
        with self.assertRaises(ValueError): self.cancel()
        self.assertEqual(self.outbox.status(self.scope, FIRST)['state'], 'ready')

    def test_killed_requester_after_signing_can_be_fenced(self):
        ctx = get_context('spawn')
        started, release, result = ctx.Event(), ctx.Event(), ctx.Queue()
        process = ctx.Process(target=delayed_prepare, args=(str(self.outbox_path), str(self.signer_path),
                                                           self.scope, started, release, result, True))
        process.start()
        try:
            self.assertTrue(started.wait(15))
            process.terminate()
            process.join(15)
            self.assertFalse(process.is_alive())
            self.assertEqual(ZoneOutbox(self.outbox_path).status(self.scope, FIRST)['state'], 'signing')
            self.assertEqual(self.cancel()['signed_sequence'], 1)
            self.enqueue_second()
            self.assertEqual(real_sign(self.signer_path, self.scope, SECOND, self.intent)['body']['sequence'], 2)
        finally:
            if process.is_alive():
                process.terminate()
                process.join()
            result.close()

    def _check_late(self, sign_first):
        ctx = get_context('spawn')
        started, release, result = ctx.Event(), ctx.Event(), ctx.Queue()
        process = ctx.Process(target=delayed_prepare, args=(str(self.outbox_path), str(self.signer_path),
                                    self.scope, started, release, result, sign_first))
        process.start()
        try:
            self.assertTrue(started.wait(15))
            receipt = self.cancel()
            self.assertEqual(receipt['signed_sequence'], 1 if sign_first else None)
            self.enqueue_second()
            release.set()
            status, detail = result.get(timeout=15)
            self.assertEqual(status, 'error')
            self.assertIn('canceled before archive commit' if sign_first else 'fenced', detail)
            self.assertEqual(self.outbox.status(self.scope, FIRST)['state'], 'abandoned')
            sequence = real_sign(self.signer_path, self.scope, SECOND, self.intent)['body']['sequence']
            self.assertEqual(sequence, 2 if sign_first else 1)
        finally:
            release.set()
            process.join(15)
            if process.is_alive():
                process.terminate()
                process.join()
            result.close()

    def test_fenced_request_cannot_sign_later(self):
        self._check_late(False)

    def test_signed_late_result_cannot_revive_canceled_item(self):
        self._check_late(True)


if __name__ == '__main__': unittest.main()
