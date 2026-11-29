"""Exact quadratic answers and independently checked, bounded certificates."""
import importlib.util
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fourthgraph.workflow.formula_constraints import compile_assertion_mapping
from fourthgraph.workflow.formula_constraints import typed_model_digest
from fourthgraph.workflow.forth_cpn_compile import compile_forth_cpn
from tests.test_cpn_assertion_binding import has_chain_gang, replay
from tests.test_forth_typed_cpn import no_json


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'projects/workflow-examples/joint-complex-quadratic'
SOURCE = EXAMPLE / 'quadratic-calculator.fth'
MATH_LIMIT = 1_358_187_913
MAX_DISCRIMINANT = 9_223_372_035_096_477_845
MAX_FLOOR = 3_037_000_499


def algebraic_root(p, sign, radicand, denominator, imaginary, multiplicity):
    return {'p': p, 'sign': sign, 'radicand': radicand, 'denominator': denominator,
            'imaginary': imaginary, 'multiplicity': multiplicity}


@unittest.skipUnless(importlib.util.find_spec('wasmtime'), 'requires Python wasmtime')
class QuadraticWasmCertificateTests(unittest.TestCase):
    def verify(self, coefficients, domain, roots, **kwargs):
        from fourthgraph.workflow.quadratic_certificate_wasm import verify_quadratic_wasm
        model = {'coefficients': list(coefficients), 'domain': domain}
        digest = typed_model_digest(model)
        return verify_quadratic_wasm(model, roots, expected_model_sha256=digest,
                                     certificate_model_sha256=kwargs.pop('certificate_model_sha256', digest),
                                     **kwargs)

    def test_exact_answers_and_multiplicities_in_real_and_complex_domains(self):
        # Preserve a nonreduced radical form: (p ± sqrt(D))/q is exact even
        # when D is a square.  Every vector is independent of a host solver.
        pairs = lambda p, d, q, imaginary: [algebraic_root(p, -1, d, q, imaginary, 1),
                                             algebraic_root(p, 1, d, q, imaginary, 1)]
        cases = [
            ([2, -3, 1], 'real', pairs(3, 1, 4, 0)),     # 1/2, 1
            ([-2, 3, -1], 'real', pairs(3, 1, 4, 0)),    # same roots, negative a
            ([1, 0, -2], 'real', pairs(0, 8, 2, 0)),     # ±sqrt(2)
            ([1, -2, 1], 'real', [algebraic_root(2, 0, 0, 2, 0, 2)]),
            ([1, 0, 0], 'real', [algebraic_root(0, 0, 0, 2, 0, 2)]),
            ([1, 1000, 0], 'real', pairs(-1000, 1000000, 2, 0)),
            ([-1000, 0, 0], 'real', [algebraic_root(0, 0, 0, 2000, 0, 2)]),
            ([1, 0, 1], 'real', []),
            ([1, 0, 1], 'complex', pairs(0, 4, 2, 1)),  # ±i
        ]
        with no_json():
            for coefficients, domain, roots in cases:
                with self.subTest(coefficients=coefficients, domain=domain):
                    report, code = self.verify(coefficients, domain, roots)
                    self.assertEqual(code, 0, report)
                    self.assertEqual(report['status'], 'verified')
                    self.assertTrue(report['wasm_executed'])
                    self.assertEqual(report['checker']['backend'], 'wasmtime')
                    self.assertEqual(report['checker']['host_imports'], 0)
                    reverse, code = self.verify(coefficients, domain, list(reversed(roots)))
                    self.assertEqual(code, 0, reverse)

    def test_incorrect_root_content_cannot_pass_the_wasm_checker(self):
        roots = [algebraic_root(0, -1, 8, 2, 0, 1), algebraic_root(0, 1, 8, 2, 0, 1)]
        mutations = []
        missing = deepcopy(roots); missing.pop(); mutations.append(missing)
        duplicated = deepcopy(roots); duplicated[1] = deepcopy(duplicated[0]); mutations.append(duplicated)
        bad_radicand = deepcopy(roots); bad_radicand[0]['radicand'] = 9; mutations.append(bad_radicand)
        bad_numerator = deepcopy(roots); bad_numerator[0]['p'] = 1; mutations.append(bad_numerator)
        bad_denominator = deepcopy(roots); bad_denominator[1]['denominator'] = 3; mutations.append(bad_denominator)
        bad_multiplicity = deepcopy(roots); bad_multiplicity[0]['multiplicity'] = 2; mutations.append(bad_multiplicity)
        bad_domain = deepcopy(roots); bad_domain[0]['imaginary'] = 1; mutations.append(bad_domain)
        with no_json():
            for candidate in mutations:
                with self.subTest(candidate=candidate):
                    report, code = self.verify([1, 0, -2], 'real', candidate)
                    self.assertNotEqual(code, 0, report)
                    self.assertEqual(report['status'], 'rejected')
                    self.assertTrue(report['wasm_executed'])
                    self.assertEqual(report['checker']['backend'], 'wasmtime')

    def test_source_identity_and_profile_fail_closed(self):
        roots = [algebraic_root(0, -1, 8, 2, 0, 1), algebraic_root(0, 1, 8, 2, 0, 1)]
        old_digest = typed_model_digest({'coefficients': [1, 0, -2], 'domain': 'real'})
        with no_json():
            # Multiplying by two preserves the mathematical root set but is a
            # different source statement: an old certificate must not migrate.
            report, code = self.verify([2, 0, -4], 'real', roots,
                                       certificate_model_sha256=old_digest)
            self.assertNotEqual(code, 0, report)
            self.assertEqual(report['status'], 'rejected')
            for coefficients in ([0, 1, 2], [MATH_LIMIT + 1, 0, -1]):
                with self.subTest(coefficients=coefficients):
                    report, code = self.verify(coefficients, 'real', [])
                    self.assertNotEqual(code, 0, report)
                    self.assertEqual(report['status'], 'unsupported')

    def test_noninteger_certificate_fields_never_reach_wasm(self):
        roots = [algebraic_root(0, -1, 8, 2, 0, 1), algebraic_root(0, 1, 8, 2, 0, 1)]
        with no_json():
            for field, value in (('p', True), ('imaginary', False), ('radicand', 8.0)):
                candidate = deepcopy(roots)
                candidate[0][field] = value
                with self.subTest(field=field, value=value):
                    report, code = self.verify([1, 0, -2], 'real', candidate)
                    self.assertNotEqual(code, 0, report)
                    self.assertEqual(report['status'], 'rejected')
                    self.assertFalse(report['wasm_executed'])


@unittest.skipUnless(has_chain_gang(), 'requires pinned offline chain-gang')
class QuadraticCandidateScriptTests(unittest.TestCase):
    def test_formal_forth_graph_emits_real_complex_component_checks(self):
        # This checks integer components, not solution-set completeness.
        with no_json():
            compiled, _ = compile_forth_cpn(SOURCE, target='local')
            model, _, variables, parameters, _, graph, _ = compiled
            mapping = compile_assertion_mapping(model, variables, parameters,
                                                target='script', typed_graph=graph,
                                                allow_input_subsets=True)
            self.assertEqual(mapping['status'], 'compiled', mapping)
            self.assertEqual(mapping['input_place_order'], ['z_re', 'z_im', 'a', 'b', 'c'])
            code = bytes.fromhex(mapping['artifact']['script_hex'])
            cases = [
                ([1, 0, 1, 0, -1], True), ([-1, 0, 1, 0, -1], True),
                ([0, 0, 1, 0, -1], False), ([0, 1, 1, 0, 1], True),
                ([0, -1, 1, 0, 1], True), ([0, 0, 1, 0, 1], False),
                ([1, 0, 2, -3, 1], True), ([0, 0, 2, -3, 1], False),
            ]
            for values, expected in cases:
                with self.subTest(values=values):
                    self.assertEqual(replay(code, values), expected)
            # The zero polynomial passes a residual-only Script; the
            # mathematical profile must separately reject a=0.
            self.assertTrue(replay(code, [0, 0, 0, 0, 0]))


@unittest.skipUnless(importlib.util.find_spec('wasmtime'), 'requires Python wasmtime')
class QuadraticForthEntryTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix='4thgraph-quadratic-entry-')
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name) / 'example'
        shutil.copytree(EXAMPLE, self.folder)
        self.source = self.folder / SOURCE.name

    def solve(self, coefficients, domain='real', certificate=None, **kwargs):
        from fourthgraph.workflow.forth_quadratic import solve_forth_quadratic
        return solve_forth_quadratic(self.source, coefficients, domain=domain,
                                     certificate=certificate, **kwargs)

    def test_one_entry_produces_exact_answers_for_all_domains(self):
        cases = [
            ([2, -3, 1], 'real', 1, [
                {'value': '1/2', 'kind': 'rational', 'multiplicity': 1},
                {'value': '1', 'kind': 'rational', 'multiplicity': 1}]),
            ([1, 0, -2], 'real', 8, [
                {'value': '(0 - sqrt(8))/2', 'kind': 'real_radical', 'multiplicity': 1},
                {'value': '(0 + sqrt(8))/2', 'kind': 'real_radical', 'multiplicity': 1}]),
            ([1, -2, 1], 'real', 0, [{'value': '1', 'kind': 'rational', 'multiplicity': 2}]),
            ([1, 0, 1], 'real', -4, []),
            ([1, 0, 1], 'complex', -4, [
                {'real': '0', 'imaginary': '-1', 'kind': 'gaussian_rational', 'multiplicity': 1},
                {'real': '0', 'imaginary': '1', 'kind': 'gaussian_rational', 'multiplicity': 1}]),
        ]
        with no_json():
            for coefficients, domain, discriminant, roots in cases:
                with self.subTest(coefficients=coefficients, domain=domain):
                    report, code = self.solve(coefficients, domain)
                    self.assertEqual(code, 0, report)
                    self.assertEqual(report['status'], 'verified')
                    self.assertEqual(report['discriminant'], discriminant)
                    self.assertEqual(report['roots'], roots)
                    self.assertTrue(report['verification']['wasm_executed'])
                    self.assertEqual(report['verification']['radicand_is_square'],
                                     discriminant in (0, 1, -4))
                    self.assertEqual(report['verification']['checker']['backend'], 'wasmtime')
                    self.assertEqual(report['verification']['checker']['host_imports'], 0)

    def test_certificate_order_and_complete_root_set_are_checked(self):
        with no_json():
            report, code = self.solve([1, 0, -2])
            self.assertEqual(code, 0, report)
            original = report['certificate']
            reversed_certificate = deepcopy(original)
            reversed_certificate['roots'].reverse()
            reordered, code = self.solve([1, 0, -2], certificate=reversed_certificate)
            self.assertEqual(code, 0, reordered)
            self.assertEqual(set(tuple(sorted(root.items())) for root in report['roots']),
                             set(tuple(sorted(root.items())) for root in reordered['roots']))
            for action in ('omitted', 'duplicate', 'multiplicity'):
                certificate = deepcopy(original)
                if action == 'omitted':
                    certificate['roots'].pop()
                elif action == 'duplicate':
                    certificate['roots'][1] = deepcopy(certificate['roots'][0])
                else:
                    certificate['roots'][0]['multiplicity'] = 2
                with self.subTest(action=action):
                    rejected, code = self.solve([1, 0, -2], certificate=certificate)
                    self.assertNotEqual(code, 0, rejected)
                    self.assertEqual(rejected['status'], 'rejected')
                    self.assertTrue(rejected['verification']['wasm_executed'])

    def test_different_polynomial_and_source_cannot_reuse_certificate(self):
        with no_json():
            first, code = self.solve([1, 0, -2])
            self.assertEqual(code, 0, first)
            second, code = self.solve([2, 0, -4])
            self.assertEqual(code, 0, second)
            self.assertNotEqual(first['model_sha256'], second['model_sha256'])
            rejected, code = self.solve([2, 0, -4], certificate=first['certificate'])
            self.assertNotEqual(code, 0, rejected)
            self.assertEqual(rejected['status'], 'rejected')
            relabelled = deepcopy(first['certificate'])
            relabelled['model_sha256'] = second['model_sha256']
            rejected, code = self.solve([2, 0, -4], certificate=relabelled)
            self.assertNotEqual(code, 0, rejected)
            self.assertEqual(rejected['status'], 'rejected')
            self.assertTrue(rejected['verification']['wasm_executed'])
            mismatch, code = self.solve([2, 0, -4], expected_model_sha256=first['model_sha256'])
            self.assertNotEqual(code, 0, mismatch)
            self.assertEqual(mismatch['status'], 'rejected')
            self.source.write_text(self.source.read_text() + '\n\\ distinct source identity\n', encoding='utf-8')
            changed, code = self.solve([1, 0, -2], certificate=first['certificate'])
            self.assertNotEqual(code, 0, changed)
            self.assertEqual(changed['status'], 'rejected')

    def test_domains_checker_hash_and_all_shared_ports_are_bound(self):
        with no_json():
            first, code = self.solve([1, 0, 1], domain='complex')
            self.assertEqual(code, 0, first)
            other, code = self.solve([1, 0, 1], domain='real', certificate=first['certificate'])
            self.assertNotEqual(code, 0, other)
            self.assertEqual(other['status'], 'rejected')
            checker = first['verification']['checker']['wasm_sha256']
            checked, code = self.solve([1, 0, 1], domain='complex', checker_sha256=checker)
            self.assertEqual(code, 0, checked)
            bad, code = self.solve([1, 0, 1], domain='complex', checker_sha256='00' * 32)
            self.assertNotEqual(code, 0, bad)
            self.assertNotEqual(bad['status'], 'verified')
            original = self.source.read_text()
            for expression in ('port-re z-re sharing', 'port-im z-im sharing',
                               'port-a coefficient-a sharing', 'port-b coefficient-b sharing',
                               'port-c coefficient-c sharing'):
                with self.subTest(missing=expression):
                    self.assertIn(expression, original)
                    self.source.write_text(original.replace(expression, '', 1), encoding='utf-8')
                    rejected, code = self.solve([1, 0, -2])
                    self.assertEqual(code, 2, rejected)
                    self.assertEqual(rejected['status'], 'unsupported')
                    self.assertIn('shared', rejected['reason'])

    def test_forth_components_and_parameter_profile_fail_closed(self):
        with no_json():
            for coefficients in ([0, 1, 2], [MATH_LIMIT + 1, 0, -1], [-MATH_LIMIT - 1, 0, -1],
                                 [True, 0, 1], [1, 0.5, 1]):
                with self.subTest(coefficients=coefficients):
                    report, code = self.solve(coefficients)
                    self.assertEqual(code, 2, report)
                    self.assertEqual(report['status'], 'unsupported')
            formula = self.folder / 'quadratic-calculator-formulas.fth'
            original = formula.read_text()
            for old, new in (('y b int* int+', 'y b int* int-'),
                             ('x b int* int+ c int+', 'x b int* int- c int+')):
                changed = original.replace(old, new, 1)
                self.assertNotEqual(changed, original)
                formula.write_text(changed, encoding='utf-8')
                report, code = self.solve([2, -3, 1], domain='complex')
                self.assertNotEqual(code, 0, report)
                self.assertNotEqual(report['status'], 'verified')

    def test_source_compiler_and_wasm_accept_large_signed_coefficients(self):
        for coefficients in ([MATH_LIMIT, MATH_LIMIT, -MATH_LIMIT],
                             [-MATH_LIMIT, -MATH_LIMIT, MATH_LIMIT]):
            with self.subTest(coefficients=coefficients):
                report, code = self.solve(coefficients)
                self.assertEqual(code, 0, report)
                self.assertEqual(report['discriminant'], MAX_DISCRIMINANT)
                self.assertEqual(report['verification']['radicand_floor_sqrt'], MAX_FLOOR)
                self.assertTrue(report['verification']['wasm_executed'])

    def test_changed_narrow_graph_does_not_gain_the_fixed_profile_lift(self):
        text = self.source.read_text(encoding='utf-8')
        old = 'coefficient-a -1000000 1000000 cpn-place'
        self.assertIn(old, text)
        self.source.write_text(text.replace(old, 'coefficient-a -2 2 cpn-place'), encoding='utf-8')
        report, code = self.solve([3, 0, -1])
        self.assertNotEqual(code, 0, report)
        self.assertNotEqual(report['status'], 'verified')

    def test_changed_formula_does_not_gain_the_fixed_profile_lift(self):
        formula = self.folder / 'quadratic-calculator-formulas.fth'
        formula.write_text(formula.read_text(encoding='utf-8') + '\n\\ different source identity\n',
                           encoding='utf-8')
        report, code = self.solve([MATH_LIMIT, 0, -1])
        self.assertNotEqual(code, 0, report)
        self.assertNotEqual(report['status'], 'verified')

    def test_missing_checker_and_empty_approval_fail_closed(self):
        with no_json():
            rejected, code = self.solve([1, 0, -2], expected_model_sha256='')
            self.assertNotEqual(code, 0, rejected)
            self.assertNotEqual(rejected['status'], 'verified')
            with patch.dict(sys.modules, {'wasmtime': None}):
                unavailable, code = self.solve([1, 0, -2])
            self.assertEqual(code, 2, unavailable)
            self.assertEqual(unavailable['status'], 'unsupported')

    def test_wasm_rejects_forged_integer_square_root_witness(self):
        cases = [([1, 0, 0], 'real', 0), ([2, -3, 1], 'real', 1),
                 ([1, 0, -2], 'real', 2), ([1000, 1000, -1000], 'real', 2236),
                 ([1000, 0, 1000], 'real', 2000), ([1000, 0, 1000], 'complex', 2000)]
        with no_json():
            for coefficients, domain, floor in cases:
                bad_values = {floor + 1, floor - 1, -1, 2237, -(1 << 63), (1 << 63) - 1}
                for fake in bad_values:
                    with self.subTest(coefficients=coefficients, domain=domain, fake=fake):
                        with patch('fourthgraph.workflow.quadratic_certificate_wasm.isqrt', return_value=fake):
                            report, code = self.solve(coefficients, domain)
                        self.assertNotEqual(code, 0, report)
                        self.assertEqual(report['status'], 'rejected')
                        self.assertTrue(report['verification']['wasm_executed'])
                        self.assertEqual(report['verification']['reason'], 'invalid_square_root_witness')

    def test_formal_cli_accepts_and_rechecks_certificate(self):
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn',
                   'solve-forth-quadratic', str(self.source), '1', '0', '1', '--domain', 'complex']
        path = self.folder / 'proof.json'
        run = subprocess.run(command + ['--write-certificate', str(path)], cwd=ROOT,
                             env=os.environ.copy(), capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, (run.stdout, run.stderr))
        report = json.loads(run.stdout)
        self.assertEqual(report['status'], 'verified')
        self.assertEqual([root['imaginary'] for root in report['roots']], ['-1', '1'])
        self.assertEqual(report['verification']['checker']['host_imports'], 0)
        run = subprocess.run(command + ['--certificate', str(path), '--expected-model-sha256',
                                        report['model_sha256']], cwd=ROOT, env=os.environ.copy(),
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, (run.stdout, run.stderr))
        proof = json.loads(path.read_text())
        proof['roots'].pop()
        path.write_text(json.dumps(proof), encoding='utf-8')
        run = subprocess.run(command + ['--certificate', str(path), '--expected-model-sha256',
                                        report['model_sha256']], cwd=ROOT, env=os.environ.copy(),
                             capture_output=True, text=True, timeout=30)
        self.assertNotEqual(run.returncode, 0)
        self.assertEqual(json.loads(run.stdout)['status'], 'rejected')

    def test_formal_cli_rejects_oversized_certificate_without_output(self):
        oversized = self.folder / 'oversized.json'
        output = self.folder / 'must-not-exist.json'
        oversized.write_bytes(b' ' * (1024 * 1024 + 1))
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn',
                   'solve-forth-quadratic', str(self.source), '1', '0', '-2',
                   '--certificate', str(oversized), '--write-certificate', str(output)]
        run = subprocess.run(command, cwd=ROOT, env=os.environ.copy(), capture_output=True, text=True, timeout=30)
        self.assertNotEqual(run.returncode, 0, (run.stdout, run.stderr))
        report = json.loads(run.stdout)
        self.assertEqual(report['status'], 'rejected')
        self.assertIn('file exceeds 1048576 bytes', report['reason'])
        self.assertFalse(output.exists())


    def test_formal_cli_does_not_overwrite_existing_certificate(self):
        path = self.folder / 'occupied-proof.json'
        path.write_text('keep existing', encoding='utf-8')
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn',
                   'solve-forth-quadratic', str(self.source), '1', '0', '1',
                   '--domain', 'complex', '--write-certificate', str(path)]
        run = subprocess.run(command, cwd=ROOT, env=os.environ.copy(),
                             capture_output=True, text=True, timeout=30)
        self.assertNotEqual(run.returncode, 0, (run.stdout, run.stderr))
        self.assertEqual(path.read_text(encoding='utf-8'), 'keep existing')


if __name__ == '__main__':
    unittest.main()
