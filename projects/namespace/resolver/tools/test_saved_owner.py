"""Exercise the CLI with only archived public samples."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from saved_owner import FILES
from zipfile import ZipFile, ZIP_DEFLATED


class OfflineArchive(unittest.TestCase):
    def test_saved_export(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'saved.zip'
            cmd = [sys.executable, '-B', str(Path(__file__).with_name('saved_owner.py'))]
            summary = json.loads(subprocess.check_output(cmd + ['export', path]))
            self.assertFalse(summary['chain_verified'])
            result = json.loads(subprocess.check_output(cmd + ['import', path]))
            self.assertEqual(result['publication'], 'verified_at_test_interval')
            self.assertEqual(result['resolution'], 'unavailable')
            self.assertFalse(result['chain_verified'])
            self.assertNotIn('value', result)
            self.assertIn('block_coverage', result['missing'])
            self.assertIn('same_name_lineage', result['missing'])
            with ZipFile(path) as archive:
                original = {k: archive.read(k) for k in archive.namelist()}
            root = Path(__file__).resolve().parents[1]
            directory = Path(folder) / 'owner'
            for key in FILES:
                dest = directory / key
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(original[key])
            cargo = ['cargo', 'run', '--locked', '--offline', '--quiet']
            cli = cargo + ['--example','snapshot_lookup','--','resolve','api.pay.mo']
            local = subprocess.check_output(cli + ['--owner-dir', directory], cwd=root)
            self.assertEqual(json.loads(local), result)
            pair = cargo + ['--manifest-path','scripts/namespace-overlay/Cargo.toml',
                            '--example','saved_pair','--',directory]
            replies = subprocess.check_output(pair, cwd=root).splitlines()
            self.assertEqual(len(replies), 2)
            strict = cli + ['--overlay-stdin','--snapshot','signed-100']
            old = dict(type='freeform', result=dict(proof=json.loads(original['pay.mo/proof.json'])))
            stale = subprocess.run(strict, cwd=root, capture_output=True, input=json.dumps(old).encode())
            self.assertNotEqual(stale.returncode, 0)
            self.assertFalse(stale.stdout)
            for reply in replies:
                response = json.loads(reply)
                response['chain_verified'] = True
                checked = json.loads(subprocess.check_output(strict,
                                    cwd=root, input=json.dumps(response).encode()))
                self.assertFalse(checked['chain_verified'])
                self.assertEqual(checked['resolution'], 'unavailable')
                self.assertEqual(checked['publication'], 'verified_at_test_interval')
                self.assertNotIn('value', checked)
            packet = json.loads(original['pay.mo/packet.json'])
            sig = packet['authorization']['signature']
            packet['authorization']['signature'] = sig[:-1] + ('0' if sig[-1] != '0' else '1')
            response['result'] = packet
            bad = subprocess.run(strict, cwd=root, capture_output=True,
                                 input=json.dumps(response).encode())
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn(b'signature', bad.stderr)
            self.assertFalse(bad.stdout)
            heads = json.loads(original['pay.mo/heads.json'])
            heads[1]['height'] += 1
            for key, value, reason in [
                ('pay.mo/packet.json', packet, 'signature'),
                ('pay.mo/heads.json', heads, 'different local view'),
                ('money-v11/transfer.hex', None, 'missing, extra or duplicate member'),
            ]:
                with self.subTest(member=key):
                    with ZipFile(path, 'w', ZIP_DEFLATED) as archive:
                        for k, data in original.items():
                            if key != k:
                                archive.writestr(k, data)
                            elif value is not None:
                                archive.writestr(k, json.dumps(value, sort_keys=True, separators=(',', ':')))
                    proc = subprocess.run(cmd + ['import', path], capture_output=True, text=True)
                    self.assertNotEqual(proc.returncode, 0)
                    self.assertEqual(proc.stdout, '')
                    self.assertIn(reason, proc.stderr)


if __name__ == '__main__':
    unittest.main()
