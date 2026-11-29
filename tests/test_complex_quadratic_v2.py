"""Exact Gaussian-component Forth/CPN and completeness regression coverage."""
from copy import deepcopy
import json
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'projects/workflow-examples/joint-complex-quadratic'
GFORTH = os.environ.get('GFORTH', 'gforth')


class ComplexQuadraticForthTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix='4thgraph-complex-q-')
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / 'example'
        shutil.copytree(EXAMPLE, self.folder)

    def run_candidate(self, spec, real, imag):
        candidate = self.folder / 'candidate-test.json'
        candidate.write_text(json.dumps({'values': {'z_re': real, 'z_im': imag}}))
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn',
                   'evaluate-formulas', str(self.folder / (spec + '.json')), str(candidate)]
        run = subprocess.run(command, cwd=ROOT, env=os.environ.copy(),
                             text=True, capture_output=True, timeout=30)
        self.assertTrue(run.stdout, run.stderr)
        return run.returncode, json.loads(run.stdout)

    def test_original_forth_rules_compile_and_execute_for_exact_components(self):
        cases = [
            ('a', 0, 1, 0, {'A': True}),
            ('a', 0, -1, 0, {'A': True}),
            ('a', 1, 0, 1, {'A': False}),
            ('two', 0, 1, 0, {'A': True, 'B': True}),
            ('two', 0, -1, 1, {'A': True, 'B': False}),
            ('two', 1, 0, 1, {'A': False, 'B': True}),
        ]
        for spec, x, y, expected_code, expected in cases:
            with self.subTest(spec=spec, z=[x, y]):
                code, report = self.run_candidate(spec, x, y)
                self.assertEqual(code, expected_code, report)
                self.assertTrue(all(result['forth_compiled_script_executed'] for result in report['results']))
                got = {}
                for result in report['results']:
                    got.setdefault(result['party'], []).append(result['accepted'])
                self.assertEqual({party: all(results) for party, results in got.items()}, expected)

    def test_complex_components_must_remain_connected_to_same_places(self):
        path = self.folder / 'two.json'
        spec = json.loads(path.read_text())
        # Rewiring only B's real component cannot satisfy its must_share
        # contract merely by keeping the same input port name.
        place = deepcopy(next(p for p in spec['graph']['places'] if p['name'] == 'z_re'))
        place['name'] = 'other_re'
        spec['graph']['places'].append(place)
        b_transition = next(t for t in spec['graph']['transitions'] if t['metadata']['party'] == 'B')
        real_arc = next(a for a in b_transition['inputs'] if a['place'] == 'z_re')
        real_arc['place'] = 'other_re'
        path.write_text(json.dumps(spec))
        code, report = self.run_candidate('two', 0, 1)
        self.assertEqual(code, 2, report)
        self.assertIn('must_share', report['reason'])

    def test_non_integer_and_out_of_range_components_are_rejected(self):
        for x, y in ((True, 1), (0, 10 ** 12), (0, '1')):
            with self.subTest(z=[x, y]):
                code, report = self.run_candidate('two', x, y)
                self.assertEqual(code, 2, report)
                self.assertNotEqual(report['status'], 'accepted')

    @unittest.skipUnless(shutil.which(GFORTH), 'requires Gforth')
    def test_source_derived_normalization_and_domain_are_distinct(self):
        from fourthgraph.workflow.complex_quadratic import check, describe
        from fourthgraph.workflow.formula_constraints import _digest

        _, model, _, _ = describe(self.folder / 'two.json', 'complex')
        _, real_model, _, _ = describe(self.folder / 'two.json', 'real')
        self.assertNotEqual(_digest(model), _digest(real_model))
        self.assertEqual([r['coefficients'] for r in model['rules']],
                         [[[1, 0], [0, 0], [1, 0]], [[1, 0], [-1, -1], [0, 1]]])
        self.assertNotEqual(model['rules'][0]['source_sha256'], model['rules'][1]['source_sha256'])
        self.assertEqual(model['variable'], 'z')
        self.assertEqual(model['witness_encoding']['kind'], 'bounded_gaussian_integer')
        candidate = self.folder / 'domain-candidate.json'
        candidate.write_text(json.dumps({'values': {'z_re': 0, 'z_im': 1}}))
        complex_result, code = check(self.folder / 'two.json', candidate, 'complex', gforth=GFORTH)
        self.assertEqual(code, 0, complex_result)
        self.assertEqual(complex_result['forth_execution']['backend'], 'gforth')
        self.assertEqual([r['residual'] for r in complex_result['forth_execution']['results']], [0, 0, 0, 0])
        real_result, code = check(self.folder / 'two.json', candidate, 'real', gforth=GFORTH)
        self.assertEqual(code, 1, real_result)
        self.assertEqual(real_result['status'], 'rejected')
        self.assertEqual(real_result['execution'], 'not_run')
        candidate.write_text(json.dumps({'values': {'z_re': 0, 'z_im': 0.5}}))
        unsupported, code = check(self.folder / 'two.json', candidate, 'complex', gforth=GFORTH)
        self.assertEqual(code, 2, unsupported)
        self.assertEqual(unsupported['status'], 'unsupported')

    @unittest.skipUnless(shutil.which(GFORTH), 'requires Gforth')
    def test_direct_gforth_executes_source_snapshots_and_is_not_host_emulation(self):
        from fourthgraph.workflow.complex_gforth import gforth_check
        from fourthgraph.workflow.complex_quadratic import describe
        from fourthgraph.workflow.path_verify import PathError

        path = self.folder / 'two.json'
        source_model, _, _, _ = describe(path, 'complex')
        for (real, imag), residuals in [((0, 1), [0, 0, 0, 0]),
                                         ((0, -1), [0, 0, -2, 2]),
                                         ((1, 0), [2, 0, 0, 0]),
                                         ((2, -1), [4, -4, 0, -4])]:
            with self.subTest(z=[real, imag]):
                result = gforth_check(path, {'z_re': real, 'z_im': imag}, source_model, gforth=GFORTH)
                self.assertEqual(result['backend'], 'gforth')
                self.assertEqual(result['status'], 'executed')
                self.assertEqual([row['residual'] for row in result['results']], residuals)
                self.assertEqual({item['path'] for item in result['sources']}, {'forth/a.fth', 'forth/b.fth'})
        with self.assertRaises(PathError):
            gforth_check(path, {'z_re': 0, 'z_im': 1}, source_model, gforth='/nonexistent/gforth')
        source = self.folder / 'forth/b.fth'
        source.write_text(source.read_text().replace('re int- im int+', 're int- im int+ 1 int+'))
        with self.assertRaises(PathError):
            gforth_check(path, {'z_re': 0, 'z_im': 1}, source_model, gforth=GFORTH)

    def test_native_forth_profile_rejects_extra_executable_declarations(self):
        from fourthgraph.workflow.complex_gforth import _source_profile
        from fourthgraph.workflow.path_verify import PathError

        raw = (self.folder / 'forth/a.fth').read_bytes()
        _source_profile(raw, ['a-real', 'a-imag'])
        for suffix in (b'\nbye\n', b'\n: extra 1 . ;\n'):
            with self.subTest(suffix=suffix), self.assertRaises(PathError):
                _source_profile(raw + suffix, ['a-real', 'a-imag'])

    @unittest.skipUnless(shutil.which(GFORTH), 'requires Gforth')
    def test_candidate_cli_runs_gforth_and_cross_checks_development_script(self):
        candidate = self.folder / 'candidate-cli.json'
        for point, expected_code, expected_residuals in (
                ((0, 1), 0, [0, 0, 0, 0]),
                ((0, -1), 1, [0, 0, -2, 2]),
                ((1, 0), 1, [2, 0, 0, 0])):
            with self.subTest(point=point):
                candidate.write_text(json.dumps({'values': {'z_re': point[0], 'z_im': point[1]}}))
                command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn',
                           'evaluate-complex-quadratic', str(self.folder / 'two.json'), str(candidate),
                           '--domain', 'complex', '--gforth', GFORTH]
                run = subprocess.run(command, cwd=ROOT, env=os.environ.copy(), text=True,
                                     capture_output=True, timeout=30)
                self.assertTrue(run.stdout, run.stderr)
                report = json.loads(run.stdout)
                self.assertEqual(run.returncode, expected_code, report)
                self.assertEqual(report['forth_execution']['backend'], 'gforth')
                self.assertEqual([r['residual'] for r in report['forth_execution']['results']], expected_residuals)
                self.assertEqual([r['residual'] for r in report['results']], expected_residuals)
                self.assertTrue(all(r['forth_compiled_script_executed'] for r in report['results']))
        command[-1] = '/nonexistent/gforth'
        run = subprocess.run(command, cwd=ROOT, env=os.environ.copy(), text=True,
                             capture_output=True, timeout=30)
        self.assertTrue(run.stdout, run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual(run.returncode, 2, report)
        self.assertEqual(report['status'], 'error')
        self.assertIn('Gforth', report['reason'])


@unittest.skipUnless(importlib.util.find_spec('wasmtime'), 'requires Python wasmtime')
class ComplexQuadraticCertificateTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix='4thgraph-complex-certificate-')
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / 'example'
        shutil.copytree(EXAMPLE, self.folder)

    def fixture(self, name, domain):
        from fourthgraph.workflow.complex_quadratic import describe
        from fourthgraph.workflow.formula_constraints import _digest

        _, model, _, _ = describe(self.folder / (name + '.json'), domain)
        digest = _digest(model)
        rules = [{'name': 'A', 'roots': [[0, 1], [0, -1]]}]
        if name == 'two':
            rules.append({'name': 'B', 'roots': [[0, 1], [1, 0]]})
        roots = ([[0, 1], [0, -1]] if name == 'a' else [[0, 1]]) if domain == 'complex' else []
        return model, {'schema': '4thgraph.gaussian-roots/1', 'model_sha256': digest,
                       'rules': rules, 'intersection': roots}, digest

    def verify(self, model, certificate, digest):
        from fourthgraph.workflow.gaussian_certificate import verify
        return verify(model, certificate, digest)

    def run_certificate_cli(self, spec, certificate, domain, digest):
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn',
                   'verify-complex-quadratic', str(self.folder / (spec + '.json')), str(certificate),
                   '--domain', domain, '--expected-model-sha256', digest]
        run = subprocess.run(command, cwd=ROOT, env=os.environ.copy(), text=True,
                             capture_output=True, timeout=30)
        self.assertTrue(run.stdout, run.stderr)
        return run.returncode, json.loads(run.stdout)

    def test_fixed_certificates_bind_recompiled_source_at_cli(self):
        directory = self.folder / 'certificates'
        digests = json.loads((directory / 'expected-models.json').read_text())
        for name, domain, expected in (('a', 'complex', [[0, 1], [0, -1]]),
                                       ('a', 'real', []), ('two', 'complex', [[0, 1]]),
                                       ('two', 'real', [])):
            with self.subTest(name=name, domain=domain):
                label = name + '-' + domain
                certificate = directory / (label + '.json')
                code, result = self.run_certificate_cli(name, certificate, domain, digests[label])
                self.assertEqual(code, 0, result)
                self.assertEqual(result['status'], 'verified')
                self.assertEqual(result['intersection'], expected)
                self.assertEqual(result['model_sha256'], digests[label])
        code, result = self.run_certificate_cli('two', directory / 'two-complex.json',
                                                'real', digests['two-real'])
        self.assertNotEqual(code, 0, result)
        self.assertNotEqual(result['status'], 'verified')
        code, result = self.run_certificate_cli('two', directory / 'a-complex.json',
                                                'complex', digests['two-complex'])
        self.assertNotEqual(code, 0, result)
        self.assertNotEqual(result['status'], 'verified')

    def test_complete_roots_and_intersection_in_both_domains(self):
        for name, domain, expected in (
                ('a', 'complex', [[0, 1], [0, -1]]),
                ('a', 'real', []), ('two', 'complex', [[0, 1]]), ('two', 'real', [])):
            with self.subTest(model=name, domain=domain):
                model, certificate, digest = self.fixture(name, domain)
                report, code = self.verify(model, certificate, digest)
                self.assertEqual(code, 0, report)
                self.assertEqual(report['status'], 'verified')
                self.assertEqual(report['intersection'], expected)
                self.assertEqual(report['checker']['backend'], 'wasmtime')
                self.assertEqual(report['checker']['host_imports'], 0)

    def test_missing_duplicate_and_independently_selected_roots_are_not_complete(self):
        from fourthgraph.workflow.path_verify import PathError

        model, original, digest = self.fixture('two', 'complex')
        omitted_rule_root = deepcopy(original)
        omitted_rule_root['rules'][0]['roots'].pop()
        with self.assertRaises(PathError):
            self.verify(model, omitted_rule_root, digest)
        duplicate_rule_root = deepcopy(original)
        duplicate_rule_root['rules'][0]['roots'][1] = [0, 1]
        report, code = self.verify(model, duplicate_rule_root, digest)
        self.assertNotEqual(code, 0, report)
        self.assertEqual(report['status'], 'rejected')
        for mixed in ([], [[0, -1]], [[1, 0]], [[0, 1], [0, 1]]):
            with self.subTest(intersection=mixed):
                certificate = deepcopy(original)
                certificate['intersection'] = mixed
                report, code = self.verify(model, certificate, digest)
                self.assertNotEqual(code, 0, report)
                self.assertNotEqual(report['status'], 'verified')
        wrong_root = deepcopy(original)
        wrong_root['rules'][1]['roots'][1] = [1, 1]
        report, code = self.verify(model, wrong_root, digest)
        self.assertNotEqual(code, 0, report)
        self.assertNotEqual(report['status'], 'verified')

    def test_cannot_reuse_certificate_across_domain_or_changed_source(self):
        from fourthgraph.workflow.complex_quadratic import describe
        from fourthgraph.workflow.formula_constraints import _digest
        from fourthgraph.workflow.path_verify import PathError

        model, original, digest = self.fixture('two', 'complex')
        real, _, real_digest = self.fixture('two', 'real')
        report, code = self.verify(real, original, real_digest)
        self.assertNotEqual(code, 0, report)
        self.assertEqual(report['reason'], 'certificate_model_mismatch')
        # Even replacing the domain hash cannot turn a complex intersection
        # containing i into a valid set of real roots.
        relabelled = deepcopy(original)
        relabelled['model_sha256'] = real_digest
        report, code = self.verify(real, relabelled, real_digest)
        self.assertNotEqual(code, 0, report)
        self.assertNotEqual(report['status'], 'verified')
        source = self.folder / 'forth/b.fth'
        source.write_text(source.read_text().replace('re int- im int+', 're int- im int+ 1 int+'))
        _, changed, _, _ = describe(self.folder / 'two.json', 'complex')
        changed_digest = _digest(changed)
        self.assertNotEqual(changed_digest, digest)
        report, code = self.verify(changed, original, changed_digest)
        self.assertNotEqual(code, 0, report)
        self.assertEqual(report['reason'], 'certificate_model_mismatch')
        relabelled = deepcopy(original)
        relabelled['model_sha256'] = changed_digest
        report, code = self.verify(changed, relabelled, changed_digest)
        self.assertNotEqual(code, 0, report)
        self.assertNotEqual(report['status'], 'verified')
        with self.assertRaises(PathError):
            self.verify(model, original, real_digest)
        self.assertEqual(_digest(model), digest)

    def test_unsupported_root_encoding_is_not_reported_as_no_solution(self):
        from fourthgraph.workflow.formula_constraints import _digest
        from fourthgraph.workflow.path_verify import PathError

        model, original, digest = self.fixture('a', 'complex')
        fractional = deepcopy(original)
        fractional['rules'][0]['roots'][0] = [0.5, 0]
        with self.assertRaises(PathError):
            self.verify(model, fractional, digest)
        too_large = deepcopy(original)
        too_large['rules'][0]['roots'][0] = [1001, 0]
        report, code = self.verify(model, too_large, digest)
        self.assertEqual(code, 2, report)
        self.assertEqual(report['status'], 'unsupported')
        self.assertIsNone(report['intersection'])
        # Distinct roots are a stated narrow profile: double roots cannot be
        # misrepresented by a duplicate certificate as an empty set.
        double_model = deepcopy(model)
        double_model['rules'][0]['coefficients'] = [[1, 0], [0, 0], [0, 0]]
        double_digest = _digest(double_model)
        double_cert = {'schema': '4thgraph.gaussian-roots/1', 'model_sha256': double_digest,
                       'rules': [{'name': 'A', 'roots': [[0, 0], [0, 0]]}], 'intersection': []}
        report, code = self.verify(double_model, double_cert, double_digest)
        self.assertEqual(code, 2, report)
        self.assertEqual(report['status'], 'unsupported')
        self.assertIsNone(report['intersection'])


if __name__ == '__main__':
    unittest.main()
