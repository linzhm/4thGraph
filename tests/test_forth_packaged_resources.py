"""Packaged Gforth programs are bounded snapshots, including in zipapps."""
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from fourthgraph.workflow import forth_resources
from fourthgraph.workflow.path_verify import PathError

ROOT = Path(__file__).resolve().parents[1]
GFORTH = os.environ.get('GFORTH', 'gforth')


class ResourceTests(unittest.TestCase):
    def test_wide_reference_is_identical_to_example(self):
        example = ROOT / 'projects/workflow-examples/joint-complex-quadratic-wide/wide-reference.fth'
        self.assertEqual(forth_resources.read_forth_source('wide-reference.fth'), example.read_bytes())

    def test_bundled_source_is_bounded_and_names_are_allowlisted(self):
        class Resource:
            def joinpath(self, name):
                return self
            def open(self, mode):
                return BytesIO(b'x' * (forth_resources._MAX_SOURCE_BYTES + 1))
        with patch.object(forth_resources, 'files', return_value=Resource()):
            with self.assertRaisesRegex(PathError, 'exceeds size limit'):
                forth_resources.read_forth_source('Solver.fth')
            with self.assertRaisesRegex(PathError, 'unknown bundled'):
                forth_resources.read_forth_source('../Solver.fth')

    def test_wide_digest_describes_the_executed_snapshot(self):
        from fourthgraph.workflow.wide_forth import evaluate
        raw = b'fixed source snapshot'
        def execute(argv, **kwargs):
            self.assertEqual(Path(argv[1]).read_bytes(), raw)
            return subprocess.CompletedProcess(argv, 0, 'WIDE-RESIDUALS/1 1 2 3 4', '')
        with patch('fourthgraph.workflow.wide_forth.read_forth_source', return_value=raw), \
             patch('fourthgraph.workflow.wide_forth.subprocess.run', side_effect=execute):
            result = evaluate(0, 0)
        self.assertEqual(result['source_sha256'], sha256(raw).hexdigest())

    @unittest.skipUnless(shutil.which(GFORTH), 'requires Gforth')
    def test_zip_import_executes_reference_and_shim_from_package(self):
        with TemporaryDirectory(prefix='4thgraph-resource-zip-') as directory:
            folder = Path(directory)
            archive = folder / 'package.zip'
            with ZipFile(archive, 'w', ZIP_DEFLATED) as z:
                for path in (ROOT / 'src/fourthgraph').rglob('*'):
                    if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc':
                        z.write(path, path.relative_to(ROOT / 'src'))
            spec = ROOT / 'projects/workflow-examples/joint-complex-quadratic/two.json'
            program = '''
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from fourthgraph.workflow import wide_forth, complex_gforth
from fourthgraph.workflow.formula_constraints import compile_model
assert '.zip/' in wide_forth.__file__, wide_forth.__file__
model, _, _, _, _ = compile_model(Path(sys.argv[2]))
a = wide_forth.evaluate(0, 0, gforth=sys.argv[3])
b = complex_gforth.gforth_check(Path(sys.argv[2]), {'z_re': 0, 'z_im': 1}, model, gforth=sys.argv[3])
print(json.dumps({'wide': a['source_sha256'], 'shim': b['shim_sha256']}))
'''
            run = subprocess.run([sys.executable, '-c', program, str(archive), str(spec), GFORTH],
                                 cwd=folder, env=os.environ.copy(), text=True, capture_output=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            result = json.loads(run.stdout)
            for key, resource in (('wide', 'wide-reference.fth'), ('shim', 'complex_formula_host.fth')):
                self.assertEqual(result[key], sha256(forth_resources.read_forth_source(resource)).hexdigest())


if __name__ == '__main__':
    unittest.main()
