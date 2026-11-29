"""Verify the packaged linear solver's resource bounds and native entry point."""
from hashlib import sha256
from io import BytesIO
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fourthgraph.workflow import forth_resources
from fourthgraph.workflow.path_verify import PathError

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'projects/workflow-examples/joint-linear'
GFORTH = os.environ.get('FOURTHGRAPH_GFORTH') or shutil.which('gforth')
NATIVE = os.environ.get('FOURTHGRAPH_NATIVE_BIN')


class PackagedResourceTests(unittest.TestCase):
    def test_resource_is_allowlisted_and_bounded(self):
        class Oversized:
            def joinpath(self, name):
                return self
            def open(self, mode):
                return BytesIO(b'x' * (forth_resources._MAX_SOURCE_BYTES + 1))
        with patch.object(forth_resources, 'files', return_value=Oversized()):
            with self.assertRaisesRegex(PathError, 'exceeds size limit'):
                forth_resources.read_forth_source('Solver.fth')
            with self.assertRaisesRegex(PathError, 'unknown bundled'):
                forth_resources.read_forth_source('../Solver.fth')

    @unittest.skipUnless(GFORTH and importlib.util.find_spec('wasmtime'), 'requires Gforth and Wasmtime')
    def test_solver_reports_digest_of_executed_snapshot(self):
        from fourthgraph.workflow.linear_solver import solve
        digest = json.loads((EXAMPLE / 'certificates/expected-models.json').read_text())['two']
        original_run = subprocess.run
        executed = []
        def capture(args, **kwargs):
            executed.append(sha256(Path(args[1]).read_bytes()).hexdigest())
            return original_run(args, **kwargs)
        with patch('fourthgraph.workflow.linear_solver.subprocess.run', side_effect=capture):
            report, code = solve(EXAMPLE / 'two.json', digest, gforth=GFORTH)
        self.assertEqual(code, 0, report)
        self.assertEqual(report['status'], 'solution_verified')
        self.assertEqual(executed, [report['solver']['source_sha256']])


@unittest.skipUnless(NATIVE and GFORTH, 'requires built native executable and Gforth')
class NativeLinearTests(unittest.TestCase):
    def test_native_solver_checks_certificate_in_wasmtime(self):
        with TemporaryDirectory(prefix='4thgraph-native-linear-') as temporary:
            example = Path(temporary) / 'joint-linear'
            shutil.copytree(EXAMPLE, example)
            digest = json.loads((example / 'certificates/expected-models.json').read_text())['two']
            run = subprocess.run([NATIVE, 'cpn', 'solve-linear', str(example / 'two.json'),
                                  '--expected-model-sha256', digest, '--gforth', GFORTH],
                                 cwd=temporary, capture_output=True, text=True, timeout=60)
            self.assertEqual(run.returncode, 0, run.stderr or run.stdout)
            report = json.loads(run.stdout)
            self.assertEqual(report['status'], 'solution_verified')
            self.assertEqual(report['verification']['completeness_check']['checker']['backend'], 'wasmtime')


if __name__ == '__main__':
    unittest.main()
