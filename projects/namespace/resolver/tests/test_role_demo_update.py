"""Real signer, outbox, Zone validation and stores; fake SMT and transport."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from cryptography.hazmat.primitives.asymmetric import ec

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'python'), str(ROOT / 'fourthgraph/namespace')]
from bsv_offchain_resolution import check_archive
from bsv_signed_overlay_backend import SignedOverlayBackend
from bsv_signed_zone_store import VerifiedArchive
from role_demo_update import DemoZoneUpdater, PreviewStale
from yns_offchain_signer import SnapshotSigner
from yns_offchain_wire import compressed_public_key, make_policy, public_key_hash160, sign_authorization, sign_snapshot
from yns_zone_outbox import ZoneOutbox


def root(records):
    return sha256(json.dumps(records, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def fake_wasm(_config, command, **fields):
    if command != 'zone_root': raise ValueError('unexpected fake WASM call')
    return {'zone': root(fields['records'])}


class DemoUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.patcher = patch('bsv_offchain_resolution._wasm', side_effect=fake_wasm)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.owner, self.agent = [ec.derive_private_key(n, ec.SECP256K1()) for n in (1, 2)]
        self.context = {'network': 'aa'*32, 'namespace_root': {'txid': '01'*32, 'vout': 0},
                        'zone': 'pay.mo', 'child_root': {'txid': '02'*32, 'vout': 0},
                        'child_round': '00'*32, 'rules': 'bb'*32, 'outpoint': {'txid': '03'*32, 'vout': 0}}
        self.policy = make_policy(agent_pubkey=compressed_public_key(self.agent), not_before=100,
                                  policy_not_after=200, max_record_lifetime=30, max_advertised_ttl=10,
                                  record_types=['A'])
        self.auth = sign_authorization(self.policy, self.context, self.owner)
        self.head = SimpleNamespace(domain='pay.mo', policy_value=self.policy, context=self.context,
            owner_hash160=public_key_hash160(compressed_public_key(self.owner)), target='ef'*32, height=114,
            control_outpoint='03'*32+':0')
        self.wasm = SimpleNamespace()
        self.signer = SnapshotSigner.create(self.work/'signer.db')
        self.outbox = ZoneOutbox.create(self.work/'outbox.db')
        self.source = self.backend('source')
        self.mirror = self.backend('mirror')
        self.origin = {'source': self.source, 'mirror': self.mirror}
        records = [{'key': {'relative': 'api', 'kind': 'A'}, 'value': '192.0.2.57'},
                   {'key': {'relative': 'www', 'kind': 'A'}, 'value': '192.0.2.7'}]
        snapshot = self.signer.prepare(self.policy, self.context, self.head.owner_hash160, self.auth,
                publication_id='01'*16, zone_root=root(records), not_before=110, not_after=130, ttl=10,
                agent_key=self.agent, time_low=111, time_high=112)
        archive = {'authorization': self.auth, 'snapshot': snapshot, 'records': records}
        for service in (self.source, self.mirror):
            self.assertEqual(service.run('import', {'archive': archive})['status'], 'accepted')
        self.updater = self.make_updater()

    def backend(self, name):
        service = object.__new__(SignedOverlayBackend)
        service.authority = self.head
        service.wasm, service.domain, service.time = self.wasm, 'pay.mo', {'time_low': 111, 'time_high': 112}
        service.store_path, service.max_archive_bytes = self.work/(name+'.db'), 100000
        def check(raw):
            checked = check_archive(self.wasm, self.head, **json.loads(raw), **service.time)
            return VerifiedArchive(scope=checked['scope'], target=self.head.target, height=self.head.height,
                sequence=checked['sequence'], snapshot_digest=checked['snapshot_digest'], domain='pay.mo')
        service._verify_new = check
        return service

    def send(self, origin, question):
        query = question['query']
        result = self.origin[origin].run(query['operation'], {k: v for k, v in query.items()
                    if k not in ('domain', 'operation')})
        return {'outputs': [{'txid': self.context['outpoint']['txid'], 'outputIndex': 0, 'context': result}],
                'responseBytes': len(json.dumps(result))}

    def make_updater(self):
        return DemoZoneUpdater(source=self.source, mirror=self.mirror, source_origin='source', mirror_origin='mirror',
            send=self.send, wasm=self.wasm, signer=self.signer, outbox=self.outbox, agent_key=self.agent,
            authorization=self.auth, time_low=111, time_high=112, lock_path=self.work/'update.lock')

    def other_archive(self, value, publication_id='99'*16):
        records = [{'key': {'relative': 'api', 'kind': 'A'}, 'value': '192.0.2.57'},
                   {'key': {'relative': 'www', 'kind': 'A'}, 'value': value}]
        snapshot = self.signer.prepare(self.policy, self.context, self.head.owner_hash160, self.auth,
                publication_id=publication_id, zone_root=root(records), not_before=110, not_after=130, ttl=10,
                agent_key=self.agent, time_low=111, time_high=112)
        return {'authorization': self.auth, 'snapshot': snapshot, 'records': records}

    def test_mirror_newer_conflict_and_unavailable_block_preview(self):
        other = self.other_archive('192.0.2.99')
        self.assertEqual(self.mirror.run('import', {'archive': other})['status'], 'accepted')
        with self.assertRaisesRegex(ValueError, 'mirror has a newer'):
            self.updater.preview('192.0.2.58')
        alternate = self.backend('alternative')
        records = other['records']
        signed = sign_snapshot(self.auth, zone_root=root(records), sequence=1, not_before=110, not_after=130,
                               ttl=10, agent_key=self.agent)
        self.assertEqual(alternate.run('import', {'archive': other | {'snapshot': signed}})['status'], 'accepted')
        self.origin['mirror'] = alternate
        with self.assertRaisesRegex(ValueError, 'conflict at the same sequence'):
            self.updater.preview('192.0.2.58')
        self.origin.pop('mirror')
        with self.assertRaises(KeyError): self.updater.preview('192.0.2.58')

    def test_signer_ahead_blocks_new_preview(self):
        self.other_archive('192.0.2.99')
        with self.assertRaisesRegex(ValueError, 'signer head differs'):
            self.updater.preview('192.0.2.58')

    def test_mirror_advancing_after_preview_blocks_confirm(self):
        preview = self.updater.preview('192.0.2.58')
        other = self.other_archive('192.0.2.99')
        self.assertEqual(self.mirror.run('import', {'archive': other})['status'], 'accepted')
        with self.assertRaisesRegex(ValueError, 'mirror has a newer'):
            self.updater.confirm(preview['publication_id'])
        self.assertEqual(self.outbox.pending()['items'], [])

    def test_signer_committed_then_outbox_failed_recovers_same_signature(self):
        preview = self.updater.preview('192.0.2.58')
        original = self.updater._sign
        def interrupted(*args):
            original(*args)
            raise OSError('signer committed before requester failed')
        with patch.object(self.updater, '_sign', side_effect=interrupted):
            with self.assertRaises(OSError): self.updater.confirm(preview['publication_id'])
        self.assertEqual(self.outbox.status(self.updater.scope, preview['publication_id'])['state'], 'signing')
        self.assertEqual(self.make_updater().confirm(preview['publication_id'])['sequence'], 2)

    def test_queued_old_intent_cannot_sign_after_source_advances(self):
        preview = self.updater.preview('192.0.2.58')
        saved = self.updater.previews[preview['publication_id']]
        self.outbox.enqueue(self.updater.scope, preview['publication_id'], saved['intent'], ['source'],
                            authorize=self.updater._authorize, baseline=saved['baseline'] | {'source': 'source'})
        old = self.outbox.read_intent(self.updater.scope, preview['publication_id'])['baseline']
        self.assertEqual(old['sequence'], 1)
        other = self.other_archive('192.0.2.99')
        for service in (self.source, self.mirror):
            self.assertEqual(service.run('import', {'archive': other})['status'], 'accepted')
        with self.assertRaisesRegex(ValueError, 'source changed before signing'):
            self.make_updater().confirm(preview['publication_id'])
        self.assertEqual(self.source.run('inventory', {})['reference']['sequence'], 2)
        self.assertEqual(self.outbox.status(self.updater.scope, preview['publication_id'])['state'], 'queued')

    def test_competing_source_import_wins_cas(self):
        preview = self.updater.preview('192.0.2.58')
        original = self.source.run
        race = False
        def run(operation, request):
            nonlocal race
            if operation == 'import' and not race:
                race = True
                other = self.other_archive('192.0.2.99')
                self.assertEqual(original('import', {'archive': other})['status'], 'accepted')
            return original(operation, request)
        with patch.object(self.source, 'run', side_effect=run):
            with self.assertRaisesRegex(ValueError, 'publication not accepted'):
                self.updater.confirm(preview['publication_id'])
        self.assertEqual(self.source.run('inventory', {})['reference']['sequence'], 3)
        self.assertEqual(self.outbox.status(self.updater.scope, preview['publication_id'])['state'], 'ready')

    def test_preview_confirm_reconcile_and_idempotency(self):
        preview = self.updater.preview('192.0.2.58')
        self.assertEqual((preview['old_value'], preview['new_value']), ('192.0.2.57', '192.0.2.58'))
        self.assertEqual(preview['records'][1]['value'], '192.0.2.7')
        self.assertEqual(self.source.run('inventory', {})['reference']['sequence'], 1)
        self.assertEqual(self.outbox.pending()['items'], [])
        published = self.updater.confirm(preview['publication_id'])
        self.assertEqual(published['sequence'], 2)
        self.assertEqual(self.mirror.run('inventory', {})['reference']['sequence'], 1)
        self.assertEqual(self.updater.confirm(preview['publication_id']), published)
        result = self.updater.reconcile()
        self.assertEqual((result['status'], result['sequence']), ('accepted', 2))
        self.assertEqual(self.updater.reconcile()['status'], 'duplicate')
        _, _, archive, _ = self.updater._read('mirror')
        self.assertEqual(archive['records'][1]['value'], '192.0.2.7')
        self.assertEqual(self.make_updater().confirm(preview['publication_id']), published)

    def test_stale_preview_and_invalid_input_rejected(self):
        with self.assertRaises(ValueError): self.updater.preview('not an address')
        first, stale = self.updater.preview('192.0.2.58'), self.updater.preview('192.0.2.59')
        self.updater.confirm(first['publication_id'])
        with self.assertRaisesRegex(PreviewStale, 'changed since preview'):
            self.updater.confirm(stale['publication_id'])
        # A lost stale response is safe to retry within the same process.
        with self.assertRaisesRegex(PreviewStale, 'changed since preview'):
            self.updater.confirm(stale['publication_id'])
        with self.assertRaisesRegex(ValueError, 'preview expired'):
            self.make_updater().confirm(stale['publication_id'])

    def test_expired_preview_is_known_unenqueued_but_transport_error_is_not(self):
        expired = self.updater.preview('192.0.2.58')
        self.updater.previews[expired['publication_id']]['expires'] = 0
        with self.assertRaisesRegex(PreviewStale, 'expired before'):
            self.updater.confirm(expired['publication_id'])
        self.assertEqual(self.outbox.pending()['items'], [])
        fresh = self.updater.preview('192.0.2.59')
        with patch.object(self.updater, '_read', side_effect=OSError('offline')):
            with self.assertRaises(OSError): self.updater.confirm(fresh['publication_id'])
        self.assertEqual(self.outbox.pending()['items'], [])

    def test_failed_source_readback_keeps_outbox_for_retry(self):
        preview = self.updater.preview('192.0.2.58')
        original = self.updater._read
        imported = False
        original_run = self.source.run
        def run(operation, request):
            nonlocal imported
            result = original_run(operation, request)
            if operation == 'import': imported = True
            return result
        def read(origin):
            if imported and origin == 'source': raise OSError('source unavailable after import')
            return original(origin)
        with patch.object(self.updater, '_read', side_effect=read), patch.object(self.source, 'run', side_effect=run):
            with self.assertRaises(OSError): self.updater.confirm(preview['publication_id'])
        self.assertEqual(self.source.run('inventory', {})['reference']['sequence'], 2)
        self.assertEqual(len(self.outbox.pending()['items']), 1)
        self.assertEqual(self.make_updater().confirm(preview['publication_id'])['sequence'], 2)


if __name__ == '__main__': unittest.main()
