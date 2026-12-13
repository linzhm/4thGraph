"""Local runner sidecar permissions, pinned inputs, and fixture paths."""
from hashlib import sha256
from pathlib import Path
import stat
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'fourthgraph/namespace'))
import role_demo_regtest as runner


class RunnerSidecarTest(unittest.TestCase):
    def test_private_pinned_sidecar_has_no_key_material(self):
        with TemporaryDirectory() as name:
            work = Path(name).resolve()
            for index in (1, 2):
                directory = work / f'provider-{index}'
                directory.mkdir()
                (directory / 'provider.json').write_bytes(b'{}')
            demo = work / 'demo.json'
            demo.write_bytes(b'{}')
            path, pin = runner._sidecar(work, demo, b'{}')
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(work.stat().st_mode), 0o700)
            self.assertEqual(pin, sha256(path.read_bytes()).hexdigest())
            data = runner._read_pinned_json(path, pin)
            self.assertEqual((data['source'], data['mirror']), runner.ORIGINS[1:])
            self.assertEqual(data['signer'], str(work / 'publisher.sqlite'))
            self.assertEqual(data['outbox'], str(work / 'outbox.sqlite'))
            self.assertNotIn('key', data)
            path.write_bytes(b'{}')
            with self.assertRaisesRegex(ValueError, 'digest mismatch'):
                runner._read_pinned_json(path, pin)

    def test_exclusive_creation_never_overwrites_sidecar(self):
        with TemporaryDirectory() as name:
            path = Path(name) / 'config.json'
            runner._private_json(path, {'one': 1})
            with self.assertRaises(FileExistsError):
                runner._private_json(path, {'two': 2})
            self.assertEqual(path.read_bytes(), b'{"one":1}')


if __name__ == '__main__': unittest.main()
