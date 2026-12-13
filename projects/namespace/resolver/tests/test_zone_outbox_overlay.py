"""Real signer and store/backend response integration, without a node or SMT."""
from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from cryptography.hazmat.primitives.asymmetric import ec

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'python'), str(ROOT / 'fourthgraph/namespace')]
from bsv_signed_overlay_backend import SignedOverlayBackend
from bsv_signed_zone_store import SignedZoneStore, VerifiedArchive
from yns_offchain_signer import SnapshotSigner
from yns_offchain_wire import (compressed_public_key, make_policy, public_key_hash160,
                               sign_authorization, verify_authorization, verify_signed_zone)
from yns_zone_outbox import ZoneOutbox


CONTRACT = {'durable_idempotency': True, 'exclusive_scope_writer': True}


def yes(*_args): return True


class OverlayIntegrationTests(unittest.TestCase):
    def test_late_older_archive_remains_pending_after_backend_rollback(self):
        # Synthetic sequence/verification exercises the real backend store's
        # ordering; no signer, chain view, or SMT validity is implied here.
        scope, target, first, second = 'a'*64, 'b'*64, 'f'*32, '0'*32
        intent = {'authorization': {'sig': 'fixture'}, 'records': [{'value': 'old'}],
                  'zone_root': 'd'*64, 'not_before': 110, 'not_after': 130, 'ttl': 10,
                  'context': {'outpoint': 'fixture'}, 'policy_value': 'fixture', 'owner_hash160': 'e'*40}
        with TemporaryDirectory() as name:
            directory = Path(name)
            backend = object.__new__(SignedOverlayBackend)
            backend.authority = SimpleNamespace(target=target, height=114)
            backend.store_path, backend.max_archive_bytes = directory / 'provider.db', 32768
            backend._verify_new = lambda raw: VerifiedArchive(
                scope=scope, target=target, height=114, sequence=json.loads(raw)['snapshot']['sequence'],
                snapshot_digest=sha256(raw).hexdigest(), domain='pay.mo')
            outbox = ZoneOutbox.create(directory / 'outbox.db')
            outbox.enqueue(scope, first, intent, ['local'], authorize=yes)
            outbox.prepare(scope, first, signer_contract=CONTRACT, authorize=yes,
                           sign=lambda *_: {'sequence': 1}, verify=yes)
            outbox.enqueue(scope, second, intent | {'records': [{'value': 'new'}]}, ['local'], authorize=yes)
            outbox.prepare(scope, second, signer_contract=CONTRACT, authorize=yes,
                           sign=lambda *_: {'sequence': 2}, verify=yes)
            statuses = []
            def send(_destination, raw):
                result = backend.run('import', {'archive': b64encode(raw).decode('ascii')})
                statuses.append(result['status'])
                return result
            def local_receipt(_destination, receipt, digest, size):
                ref = receipt['reference']
                return (ref['scope'] == scope and ref['target'] == target and ref['height'] == 114
                        and SignedZoneStore(backend.store_path).fetch(digest, size) is not None)
            self.assertEqual(outbox.deliver(scope, second, 'local', authorize=yes, verify=yes,
                                            send=send, verify_receipt=local_receipt), 'delivered')
            with self.assertRaisesRegex(ValueError, 'publication not accepted'):
                outbox.deliver(scope, first, 'local', authorize=yes, verify=yes,
                               send=send, verify_receipt=local_receipt)
            self.assertEqual(statuses, ['accepted', 'rollback'])
            self.assertEqual(outbox.pending()['items'], [{'scope': scope, 'publication_id': first,
                                                 'state': 'ready', 'prepared': True, 'destination': 'local'}])

    def test_real_signer_backend_import_response_and_restart(self):
        owner, agent = [ec.derive_private_key(n, ec.SECP256K1()) for n in (1, 2)]
        context = {'network': 'aa'*32, 'namespace_root': {'txid': '01'*32, 'vout': 0},
                   'zone': 'pay.mo', 'child_root': {'txid': '02'*32, 'vout': 0},
                   'child_round': '00'*32, 'rules': 'bb'*32, 'outpoint': {'txid': '03'*32, 'vout': 0}}
        policy = make_policy(agent_pubkey=compressed_public_key(agent), not_before=100, policy_not_after=200,
                             max_record_lifetime=30, max_advertised_ttl=10, record_types=['A'])
        authorization = sign_authorization(policy, context, owner)
        owner_hash = public_key_hash160(compressed_public_key(owner))
        scope = verify_authorization(policy, context, owner_hash, authorization)['scope']
        intent = {'authorization': authorization, 'records': [{'key': 'api', 'value': '192.0.2.57'}],
                  'zone_root': 'cc'*32, 'not_before': 110, 'not_after': 130, 'ttl': 10,
                  'context': context, 'policy_value': policy, 'owner_hash160': owner_hash}
        publication_id, target = '10'*16, 'b'*64
        with TemporaryDirectory() as name:
            directory = Path(name)
            signer_path = directory / 'signer.db'
            SnapshotSigner.create(signer_path)
            outbox_path = directory / 'outbox.db'
            outbox = ZoneOutbox.create(outbox_path)
            def sign(actual_scope, actual_id, value):
                self.assertEqual(actual_scope, scope)
                return SnapshotSigner(signer_path).prepare(value['policy_value'], value['context'],
                    value['owner_hash160'], value['authorization'], publication_id=actual_id,
                    zone_root=value['zone_root'], not_before=value['not_before'], not_after=value['not_after'],
                    ttl=value['ttl'], agent_key=agent, time_low=111, time_high=112)
            def verify(actual_scope, value, archive):
                checked = verify_signed_zone(value['policy_value'], value['context'], value['owner_hash160'],
                    archive['authorization'], archive['snapshot'], kind='A', time_low=111, time_high=112)
                # Fixture checks exact records; it does not prove their SMT root.
                return (checked['scope'] == actual_scope and checked['zone_root'] == value['zone_root']
                        and archive['records'] == value['records'])
            backend = object.__new__(SignedOverlayBackend)
            backend.authority = SimpleNamespace(target=target, height=114)
            backend.store_path, backend.max_archive_bytes = directory / 'provider.db', 32768
            def checked_archive(raw):
                archive = json.loads(raw)
                self.assertTrue(verify(scope, intent, archive))
                checked = verify_signed_zone(policy, context, owner_hash, archive['authorization'],
                                              archive['snapshot'], kind='A', time_low=111, time_high=112)
                return VerifiedArchive(scope=scope, target=target, height=114, sequence=checked['sequence'],
                                       snapshot_digest=checked['snapshot_digest'], domain='pay.mo')
            backend._verify_new = checked_archive
            outbox.enqueue(scope, publication_id, intent, ['local'], authorize=yes)
            def interrupted(actual_scope, actual_id, value):
                sign(actual_scope, actual_id, value)
                raise RuntimeError('interruption after signer commit')
            with self.assertRaises(RuntimeError):
                outbox.prepare(scope, publication_id, signer_contract=CONTRACT, authorize=yes, sign=interrupted, verify=verify)
            outbox = ZoneOutbox(outbox_path)
            archive = outbox.prepare(scope, publication_id, signer_contract=CONTRACT, authorize=yes, sign=sign, verify=verify)
            self.assertEqual(json.loads(archive)['snapshot']['body']['sequence'], 1)
            seen = []
            def imported(_destination, raw):
                result = backend.run('import', {'archive': b64encode(raw).decode('ascii')})
                seen.append(result)
                return result
            def local_receipt(destination, receipt, digest, size):
                ref = receipt['reference']
                retained = SignedZoneStore(backend.store_path).fetch(digest, size)
                return (destination == 'local' and ref['scope'] == scope and ref['target'] == target
                        and ref['height'] == 114 and retained == archive)
            def lost(destination, raw):
                imported(destination, raw)
                raise OSError('reply lost after remote import')
            with self.assertRaises(OSError):
                outbox.deliver(scope, publication_id, 'local', authorize=yes, verify=verify, send=lost,
                               verify_receipt=local_receipt)
            outbox = ZoneOutbox(outbox_path)
            self.assertEqual(outbox.deliver(scope, publication_id, 'local', authorize=yes, verify=verify, send=imported,
                                            verify_receipt=local_receipt), 'delivered')
            self.assertEqual([r['status'] for r in seen], ['accepted', 'duplicate'])
            self.assertEqual(seen[1]['reference']['object_digest'], seen[0]['reference']['object_digest'])
            self.assertEqual(outbox.pending()['items'], [])


if __name__ == '__main__': unittest.main()
