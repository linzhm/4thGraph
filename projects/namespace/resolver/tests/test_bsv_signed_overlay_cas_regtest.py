"""CAS import against a real regtest-derived authority and Overlay process."""
from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_bsv_signed_overlay_regtest import _config, _host, _key, _submit, OLD, REQUIRED
from bsv_signed_overlay_backend import SignedOverlayBackend
from bsv_signed_overlay_client import _call, loopback_lookup
from bsv_offchain_resolution import sign_records
from yns_offchain_wire import sign_authorization
from zone_regtest import CHILD_BIDDER_SCALAR


@unittest.skipUnless(os.getenv('YNS_OVERLAY_PACKAGE_DIR') and all(os.getenv(k) for k in REQUIRED),
                     'requires real regtest inputs, pinned manifests and Overlay dependencies')
class SignedOverlayCASRegtest(unittest.TestCase):
    def test_cas_import_visible_over_real_overlay(self):
        with TemporaryDirectory(prefix='yns-cas-regtest-') as directory, ExitStack() as stack:
            work = Path(directory)
            config, _, auction = _config(work)
            self.assertIsNotNone(auction)
            config = config | {'store': 'provider.sqlite'}
            _, address = _host(stack, work / 'source', config)
            backend = SignedOverlayBackend(config, work / 'source')
            head = backend.authority
            _submit(address, config['route']['child']['beef'])
            cert = sign_authorization(head.policy_value, head.context, _key(CHILD_BIDDER_SCALAR))
            def archive(sequence, address):
                records = [{'key': {'relative': 'api', 'kind': 'A'}, 'value': address}]
                snapshot = sign_records(backend.wasm, head.domain, head.policy_value, cert, records,
                                        sequence=sequence, not_before=1000, not_after=1010, ttl=8, agent_key=_key(33))
                return {'authorization': cert, 'snapshot': snapshot, 'records': records}
            first = backend.run('import', {'archive': archive(1, '192.0.2.57')})
            self.assertEqual(first['status'], 'accepted')
            proposal = archive(2, '192.0.2.58')
            applied = backend.run('import', {'archive': proposal, 'baseline': first['reference']})
            self.assertEqual(applied['status'], 'accepted')
            self.assertEqual(backend.run('import', {'archive': proposal, 'baseline': first['reference']}),
                             {'status': 'duplicate', 'reference': applied['reference']})
            stale = dict(first['reference'], object_digest='ff' * 32)
            self.assertEqual(backend.run('import', {'archive': proposal, 'baseline': stale})['status'], 'cas_mismatch')
            def send(_, question): return loopback_lookup(address, question)
            inventory, _ = _call(send, OLD, head, 'inventory')
            self.assertEqual(inventory['reference'], applied['reference'])
            packet, _ = _call(send, OLD, head, 'record', name='api.pay.mo', kind='A')
            self.assertEqual(packet['status'], 'ready')
            self.assertEqual(packet['packet']['snapshot']['body']['sequence'], 2)


if __name__ == '__main__': unittest.main()
