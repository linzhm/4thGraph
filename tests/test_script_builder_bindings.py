"""Generic file-bound byte parameters for the Script constructor CLI."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ScriptBuilderBindingTests(unittest.TestCase):
    def run_build(self, directory, *options):
        root = Path(directory)
        env = dict(os.environ, PYTHONPATH=str(ROOT / 'src'))
        return subprocess.run([sys.executable, '-m', 'fourthgraph.workflow.protocol', 'script-build',
                               str(root / 'source.fth'), '--entry', 'build', '--output', str(root / 'out.script'),
                               *options], cwd=ROOT, env=env, capture_output=True, text=True)

    def test_file_bindings_emit_named_fields_and_reject_bad_inputs(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'source.fth').write_text('bytes-param: first 3 ;\nbytes-param: second 2 ;\n'
                                             ': build ( -- script ) bsv-empty first bsv-push second bsv-push ;\n')
            (root / 'a').write_bytes(b'abc')
            (root / 'b').write_bytes(b'xy')
            a, b = f'first={root / "a"}', f'second={root / "b"}'
            result = self.run_build(root, '--bind-bytes-file', a, '--bind-bytes-file', b)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((root / 'out.script').read_bytes(), b'\x03abc\x02xy')
            (root / 'out.script').unlink()
            cases = [(['--bind-bytes-file', a], 'missing'),
                     (['--bind-bytes-file', a, '--bind-bytes-file', a.replace('first=', 'FIRST='), '--bind-bytes-file', b], 'duplicate'),
                     (['--bind-bytes-file', a, '--bind-bytes-file', f'second={root / "a"}'], 'requires exactly 2 bytes'),
                     (['--bind-bytes-file', a, '--bind-bytes-file', b, '--bind-bytes-file', f'extra={root / "a"}'], 'unknown'),
                     (['--bind-bytes-file', 'first'], 'NAME=PATH')]
            for options, message in cases:
                with self.subTest(message=message):
                    result = self.run_build(root, *options)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(message, result.stderr)
                    self.assertFalse((root / 'out.script').exists())


if __name__ == '__main__':
    unittest.main()
