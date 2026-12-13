"""The local overlay adapter passes the complete CAS baseline to SQLite."""
from base64 import b64encode
from dataclasses import replace
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'fourthgraph/namespace'))
from bsv_signed_overlay_backend import SignedOverlayBackend
from bsv_signed_zone_store import SignedZoneStore, VerifiedArchive


class LocalOverlayCASTest(unittest.TestCase):
    def test_import_rejects_stale_baseline_and_exact_retry_survives_reopen(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'provider.sqlite'
            store = SignedZoneStore(path, max_archive_bytes=256)
            first = VerifiedArchive('11' * 32, '22' * 32, 114, 1, '33' * 32, 'pay.mo')
            second = replace(first, sequence=2, snapshot_digest='44' * 32)
            baseline = store.publish(b'first', lambda _: first).reference
            backend = SignedOverlayBackend.__new__(SignedOverlayBackend)
            backend.store_path, backend.max_archive_bytes, backend.authority = path, 256, None
            backend._verify_new = lambda _: second
            baseline_json = json.loads(baseline.encode())
            request = {'archive': b64encode(b'second').decode(), 'baseline': baseline_json}
            published = backend.run('import', request)
            self.assertEqual(published['status'], 'accepted')
            self.assertEqual(backend.run('import', request), {'status': 'duplicate', 'reference': published['reference']})
            stale = dict(baseline_json, object_digest='ff' * 32)
            self.assertEqual(backend.run('import', request | {'baseline': stale}),
                             {'status': 'cas_mismatch', 'reference': None})
            self.assertEqual(store.inventory(first.scope, first.target, first.height).object_digest,
                             published['reference']['object_digest'])
            with self.assertRaises(ValueError):
                backend.run('import', request | {'baseline': None})


if __name__ == '__main__': unittest.main()
