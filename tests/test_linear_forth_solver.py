"""Exercise the source-derived Forth solver and independent Wasmtime checker."""
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

try:
    import wasmtime  # noqa: F401
    HAS_WASM = True
except ImportError:
    HAS_WASM = False

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'projects/workflow-examples/joint-linear'
QUADRATIC = ROOT / 'projects/workflow-examples/joint-quadratic'
GFORTH = os.environ.get('GFORTH', 'gforth')
HAS_GFORTH = bool(shutil.which(GFORTH))
B4_ID = 'fad242c8a287758b4bd9f019868e14071ced4bb34ee74f2d5b1407da0c0f07af'


@unittest.skipUnless(HAS_WASM and HAS_GFORTH, 'requires Gforth and tools/requirements-linear-wasm.txt')
class ForthLinearSolverTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix='4thgraph-forth-solver-')
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / 'example'
        shutil.copytree(EXAMPLE, self.folder)
        self.ids = json.loads((self.folder / 'certificates/expected-models.json').read_text())
        self.ids['b4'] = B4_ID

    def invoke(self, *args):
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn', *map(str, args)]
        run = subprocess.run(command, cwd=ROOT, env=os.environ.copy(), text=True,
                             capture_output=True, timeout=30)
        self.assertTrue(run.stdout, run.stderr)
        return run.returncode, json.loads(run.stdout)

    def solve(self, name, *extra, expected=None):
        return self.invoke('solve-linear', self.folder / (name + '.json'),
                           '--expected-model-sha256', expected or self.ids[name],
                           '--gforth', GFORTH, *extra)

    def check(self, name, path):
        return self.invoke('verify-linear-certificate', self.folder / (name + '.json'), path,
                           '--expected-model-sha256', self.ids[name])

    def compile_case(self, name, a_expression, b_expression, *, a_total=0, b_total=0):
        """Make a source-bound case; the test does not calculate its solution."""
        from fourthgraph.workflow.formula_constraints import _digest
        from fourthgraph.workflow.linear_constraints import describe

        spec = json.loads((self.folder / 'two.json').read_text())
        for party, expression in (('a', a_expression), ('b', b_expression)):
            source = self.folder / 'forth' / (name + '-' + party + '.fth')
            source.write_text('range: variable script-int -10 11 ;\n'
                              'range: parameter script-int -10000 10001 ;\n'
                              'range: residual script-int -20000000 20000001 ;\n'
                              f'formula: {party}-rule ( variable variable parameter -- residual ) '
                              f'{{: x y total :}}\n    {expression} total int- ;\n')
            transition = next(t for t in spec['graph']['transitions'] if t['name'] == 'linear_' + party)
            transition['metadata']['source'] = 'forth/' + source.name
        for party, value in (('a', a_total), ('b', b_total)):
            next(p for p in spec['graph']['places'] if p['name'] == party + '_total')['metadata']['value'] = value
        path = self.folder / (name + '.json')
        path.write_text(json.dumps(spec))
        _, model, _, _, _ = describe(path, 'rational')
        self.ids[name] = _digest(model)

    def test_signed_pivot_swap_and_dependent_rows(self):
        # These explicit source rules exercise the Forth algorithm itself.
        # The expected values are handwritten fixtures, not a Python solver.
        self.compile_case('signed', 'x y int+', '-2 x int* y int+', a_total=9, b_total=3)
        self.compile_case('swap', 'x x int- y int+', '2 x int* y int+', a_total=9, b_total=14)
        self.compile_case('dependent', 'x y int+', '2 x int* 2 y int* int+', a_total=9, b_total=18)
        for name, kind, point, denominator in (('signed', 'unique', [2, 7], 1),
                                                ('swap', 'unique', [5, 18], 2),
                                                ('dependent', 'affine', None, None)):
            with self.subTest(name=name):
                code, report = self.solve(name)
                self.assertEqual(code, 0, report)
                self.assertEqual(report['verification']['completeness_check']['classification'], kind)
                self.assertEqual(report['verification']['completeness_check']['checker']['backend'], 'wasmtime')
                if point is not None:
                    self.assertEqual(report['certificate']['claim']['point'], point)
                    self.assertEqual(report['certificate']['claim']['denominator'], denominator)
                if name == 'swap':
                    self.assertTrue(any(op['op'] == 'swap' for op in report['certificate']['operations']))

    def test_numeric_operation_limits_and_integer_domain_are_explicitly_unsupported(self):
        self.compile_case('input-bound', '1000001 x int* y int+', 'x y int+')
        self.compile_case('factor-bound', 'x y int+', '1001 x int* y int+')
        self.compile_case('intermediate-bound', '1000 x int* 1000 y int* int+',
                          '1000000 x int* -1000 y int* int+')
        self.compile_case('steps-bound', '832040 x int* y y int- int+', '514229 x int* y int+')
        for name, reason in (('input-bound', 3), ('factor-bound', 4),
                             ('intermediate-bound', 5), ('steps-bound', 6)):
            with self.subTest(name=name):
                output = self.folder / (name + '-must-not-exist.json')
                code, report = self.solve(name, '--certificate-out', output)
                self.assertNotEqual(code, 0, report)
                self.assertEqual(report['status'], 'unsupported')
                self.assertEqual(report['forth_reason_code'], reason)
                self.assertFalse(output.exists())
        output = self.folder / 'integer-must-not-exist.json'
        code, report = self.solve('two', '--domain', 'integer', '--certificate-out', output)
        self.assertNotEqual(code, 0, report)
        self.assertEqual(report['status'], 'unsupported')
        self.assertFalse(output.exists())

    def test_certificate_output_never_replaces_existing_file_or_source(self):
        sentinel = self.folder / 'existing.json'
        sentinel.write_bytes(b'preserve this file\n')
        spec = self.folder / 'two.json'
        source_before = spec.read_bytes()
        for output, expected in ((sentinel, b'preserve this file\n'), (spec, source_before)):
            with self.subTest(output=output.name):
                code, report = self.solve('two', '--certificate-out', output)
                self.assertNotEqual(code, 0, report)
                self.assertEqual(report['status'], 'error')
                self.assertEqual(output.read_bytes(), expected)

    @unittest.skipUnless(hasattr(os, 'symlink'), 'requires symbolic links')
    def test_certificate_output_rejects_symlink_without_touching_target(self):
        target = self.folder / 'target.json'
        target.write_bytes(b'protected target\n')
        link = self.folder / 'linked.json'
        link.symlink_to(target)
        code, report = self.solve('two', '--certificate-out', link)
        self.assertNotEqual(code, 0, report)
        self.assertEqual(report['status'], 'error')
        self.assertEqual(target.read_bytes(), b'protected target\n')
        self.assertTrue(link.is_symlink())

    def test_real_forth_output_is_verified_in_wasm(self):
        # The fractions and the additional 4*x rule prevent a solver which
        # only recognizes the original integer example from passing.
        cases = [('two', 'unique', [5, 4], 1), ('b3', 'unique', [5, 13], 2),
                 ('conflict', 'empty', None, None), ('single', 'affine', None, None),
                 ('b4', 'unique', [2, 7], 1)]
        for name, kind, point, denominator in cases:
            with self.subTest(model=name):
                output = self.folder / (name + '-generated.json')
                code, report = self.solve(name, '--certificate-out', output)
                self.assertEqual(code, 0, report)
                self.assertEqual(report['status'], 'solution_verified')
                self.assertEqual(report['model_sha256'], self.ids[name])
                self.assertEqual(report['variable_order'], ['shared_x', 'shared_y'])
                self.assertTrue(output.is_file())
                certificate = json.loads(output.read_text())
                self.assertEqual(certificate, report['certificate'])
                self.assertEqual(certificate['model_sha256'], self.ids[name])
                verified = report['verification']
                self.assertEqual(verified['status'], 'certificate_verified')
                result = verified['completeness_check']
                self.assertEqual(result['classification'], kind)
                self.assertEqual(result['checker']['backend'], 'wasmtime')
                self.assertEqual(result['checker']['host_imports'], 0)
                self.assertEqual(result['claim'], certificate['claim'])
                self.assertEqual(result['replayed_rows'], certificate['final_rows'])
                if point is not None:
                    self.assertEqual(certificate['claim']['point'], point)
                    self.assertEqual(certificate['claim']['denominator'], denominator)
                code, independently_verified = self.check(name, output)
                self.assertEqual(code, 0, independently_verified)
                self.assertEqual(independently_verified['completeness_check']['classification'], kind)

    def test_generated_certificate_tamper_and_cross_instance_are_rejected(self):
        generated = self.folder / 'generated.json'
        code, report = self.solve('two', '--certificate-out', generated)
        self.assertEqual(code, 0, report)
        original = json.loads(generated.read_text())
        altered = deepcopy(original)
        add = next(operation for operation in altered['operations'] if operation['op'] == 'add')
        add['factor'] += 1
        forged = self.folder / 'tampered.json'
        forged.write_text(json.dumps(altered))
        code, result = self.check('two', forged)
        self.assertEqual(code, 1, result)
        self.assertEqual(result['completeness_check']['checker']['backend'], 'wasmtime')
        self.assertEqual(result['completeness_check']['wasm_code'], -6)
        code, result = self.check('b4', generated)
        self.assertEqual(code, 1, result)
        self.assertEqual(result['completeness_check']['wasm_code'], -2)
        # Changing only the model id must not transplant a certificate to a
        # different independently compiled source model.
        relabelled = deepcopy(original)
        relabelled['model_sha256'] = self.ids['b4']
        forged.write_text(json.dumps(relabelled))
        code, result = self.check('b4', forged)
        self.assertEqual(code, 1, result)
        self.assertIn(result['completeness_check']['wasm_code'], (-6, -4))

    def test_wrong_approved_hash_and_nonlinear_model_fail_closed(self):
        output = self.folder / 'must-not-exist.json'
        code, report = self.solve('two', '--certificate-out', output, expected=self.ids['b3'])
        self.assertNotEqual(code, 0, report)
        self.assertFalse(output.exists())
        self.assertIn(report['status'], ('error', 'unsupported'))
        shutil.copytree(QUADRATIC, self.folder / 'quad')
        code, report = self.invoke('solve-linear', self.folder / 'quad/two.json',
                                   '--expected-model-sha256', self.ids['two'],
                                   '--gforth', GFORTH, '--certificate-out', output)
        self.assertNotEqual(code, 0, report)
        self.assertFalse(output.exists())
        self.assertIn('not affine', report.get('reason', ''))

    def test_rank_zero_is_unsupported_not_a_false_solution(self):
        from fourthgraph.workflow.formula_constraints import _digest
        from fourthgraph.workflow.linear_constraints import describe

        zero = self.folder / 'forth/zero.fth'
        zero.write_text('range: variable script-int -1000 1001 ;\n'
                        'range: parameter script-int -10000 10001 ;\n'
                        'range: residual script-int -30000 30001 ;\n'
                        'formula: a-rule ( variable variable parameter -- residual ) {: x y total :}\n'
                        '    x x int- y y int- int+ total total int- int+ ;\n')
        spec = json.loads((self.folder / 'single.json').read_text())
        spec['graph']['transitions'][0]['metadata']['source'] = 'forth/zero.fth'
        path = self.folder / 'zero.json'
        path.write_text(json.dumps(spec))
        _, model, _, _, _ = describe(path, 'rational')
        output = self.folder / 'must-not-exist.json'
        code, report = self.invoke('solve-linear', path, '--expected-model-sha256', _digest(model),
                                   '--gforth', GFORTH, '--certificate-out', output)
        self.assertNotEqual(code, 0, report)
        self.assertEqual(report['status'], 'unsupported')
        self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
