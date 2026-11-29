"""Run fixed completeness certificates through the actual isolated WASM."""
from copy import deepcopy
import json
import os
from pathlib import Path
import random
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


@unittest.skipUnless(HAS_WASM, 'requires pip install -r tools/requirements-linear-wasm.txt')
class LinearCertificateTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix='4thgraph-linear-cert-')
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / 'example'
        shutil.copytree(EXAMPLE, self.folder)
        self.ids = json.loads((self.folder / 'certificates/expected-models.json').read_text())

    def run_cli(self, spec, cert, *extra, expected=None):
        path = cert if isinstance(cert, Path) else self.folder / 'certificates' / (cert + '.json')
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn', 'verify-linear-certificate',
                   str(self.folder / (spec + '.json')), str(path),
                   '--expected-model-sha256', expected or self.ids[spec], *map(str, extra)]
        run = subprocess.run(command, cwd=ROOT, env=os.environ.copy(), text=True, capture_output=True)
        self.assertTrue(run.stdout, run.stderr)
        return run.returncode, json.loads(run.stdout)

    def test_fixed_certificates_run_inside_wasm(self):
        cases = [('two','unique-5-4','unique',[[1,1,9],[0,1,4]]),
                 ('b3','unique-fractions','unique',[[1,1,9],[0,2,13]]),
                 ('conflict','inconsistent','empty',[[1,1,9],[0,0,1]]),
                 ('single','affine-family','affine',[[1,1,9]])]
        for spec, cert, classification, final in cases:
            with self.subTest(spec=spec):
                code, report = self.run_cli(spec, cert)
                self.assertEqual(code, 0, report)
                self.assertEqual(report['status'], 'certificate_verified')
                result = report['completeness_check']
                self.assertEqual(result['classification'], classification)
                self.assertEqual(result['replayed_rows'], final)
                self.assertEqual(result['checker']['backend'], 'wasmtime')
                self.assertEqual(result['checker']['host_imports'], 0)
                self.assertEqual(result['domain'], 'Q')
        _, fractional = self.run_cli('b3', 'unique-fractions')
        self.assertEqual(fractional['completeness_check']['claim']['point'], [5,13])
        self.assertEqual(fractional['completeness_check']['claim']['denominator'], 2)

    def test_fixed_invalid_certificates_rejected_in_wasm(self):
        cases = [('invalid-tampered-operation', -6), ('invalid-final-rows', -6),
                 ('invalid-zero-scale', -3), ('invalid-point', -4)]
        for name, reason in cases:
            with self.subTest(name=name):
                code, report = self.run_cli('two', name)
                self.assertEqual(code, 1, report)
                self.assertEqual(report['status'], 'certificate_rejected')
                self.assertEqual(report['completeness_check']['wasm_code'], reason)
                self.assertEqual(report['completeness_check']['checker']['backend'], 'wasmtime')
                self.assertEqual(report['completeness_check']['replayed_rows_status'], 'partial_or_rejected')

    def test_cert_cannot_select_different_rule_or_instance(self):
        for spec in ('b3', 'other-instance'):
            with self.subTest(spec=spec):
                code, report = self.run_cli(spec, 'unique-5-4')
                self.assertEqual(code, 1, report)
                self.assertEqual(report['completeness_check']['wasm_code'], -2)
                self.assertEqual(report['completeness_check']['reason'], 'certificate_model_mismatch')
        # Simply relabelling the old certificate still cannot change the
        # independently compiled matrix used inside the checker.
        source = json.loads((self.folder / 'certificates/unique-5-4.json').read_text())
        source['model_sha256'] = self.ids['b3']
        forged = self.folder / 'relabeled.json'
        forged.write_text(json.dumps(source))
        code, report = self.run_cli('b3', forged)
        self.assertEqual(code, 1, report)
        self.assertIn(report['completeness_check']['wasm_code'], (-6, -4))
        # The locally approved model identity is independent of the cert.
        code, report = self.run_cli('two', 'unique-5-4', expected=self.ids['b3'])
        self.assertEqual(code, 2)
        self.assertIn('independently expected', report['reason'])
        source['system'] = [[1,0,5],[0,1,4]]
        forged.write_text(json.dumps(source))
        code, report = self.run_cli('b3', forged)
        self.assertEqual(code, 2)
        self.assertEqual(report['status'], 'error')

    def test_candidate_validity_and_completeness_are_distinct_cpn_facts(self):
        for name, flag in (('valid-q', 1), ('invalid-q', 0)):
            candidate = self.folder / 'candidates' / (name + '.json')
            code, report = self.run_cli('two', 'unique-5-4', '--candidate', candidate)
            self.assertEqual(code, 0, report)
            self.assertEqual(report['completeness_check']['classification'], 'unique')
            self.assertEqual(report['candidate_check']['status'], 'valid' if flag else 'invalid')
            marking = {t['place']: t['value'] for t in report['cpn_evidence']['marking']}
            self.assertEqual(marking, {'candidate_valid': flag, 'q_completeness_verified': 1})
        candidate = self.folder / 'candidates/valid-q.json'
        code, report = self.run_cli('two', 'invalid-zero-scale', '--candidate', candidate)
        self.assertEqual(code, 1, report)
        marking = {t['place']: t['value'] for t in report['cpn_evidence']['marking']}
        self.assertEqual(marking, {'candidate_valid': 1, 'q_completeness_verified': 0})

    def test_overly_nested_candidate_preserves_certificate_verdict(self):
        candidate = self.folder / 'nested-candidate.json'
        depth = 50_000
        candidate.write_text('[' * depth + '0' + ']' * depth, encoding='utf-8')
        for certificate, expected_status, expected_code in (
            ('unique-5-4', 'certificate_verified', 0),
            ('invalid-zero-scale', 'certificate_rejected', 1),
        ):
            with self.subTest(certificate=certificate):
                code, report = self.run_cli('two', certificate, '--candidate', candidate)
                self.assertEqual(code, expected_code, report)
                self.assertEqual(report['status'], expected_status)
                self.assertEqual(report['candidate_check']['status'], 'error')
                self.assertIn('nesting', report['candidate_check']['reason'])
                marking = {t['place']: t['value'] for t in report['cpn_evidence']['marking']}
                self.assertEqual(marking, {'q_completeness_verified': int(expected_code == 0)})

    def test_zero_denominator_self_add_bounds_and_integer_domain_fail_closed(self):
        base = json.loads((self.folder / 'certificates/unique-5-4.json').read_text())
        path = self.folder / 'mutated.json'
        cases = []
        value = deepcopy(base); value['claim']['denominator'] = 0; cases.append((value, -4))
        value = deepcopy(base); value['claim']['point'][0] = 1000001; cases.append((value, -5))
        value = deepcopy(base); value['operations'][0]['source'] = 1; cases.append((value, -3))
        value = deepcopy(base); value['operations'][0]['factor'] = 1001; cases.append((value, -3))
        value = deepcopy(base); value['claim']['kind'] = 'empty'; value['claim']['point'] = [0, 0]; cases.append((value, -4))
        value = deepcopy(base); value['claim']['kind'] = 'affine'; value['claim']['direction'] = [1, -1]; cases.append((value, -4))
        for value, expected in cases:
            path.write_text(json.dumps(value))
            code, report = self.run_cli('two', path)
            self.assertEqual(code, 1, report)
            self.assertEqual(report['completeness_check']['wasm_code'], expected)
        code, report = self.run_cli('two', 'unique-5-4', '--domain', 'integer')
        self.assertEqual(code, 2)
        self.assertIn('integer completeness is not implemented', report['reason'])

    def test_checker_identity_can_be_pinned(self):
        _, report = self.run_cli('two', 'unique-5-4')
        digest = report['completeness_check']['checker']['wasm_sha256']
        code, result = self.run_cli('two', 'unique-5-4', '--checker-sha256', digest)
        self.assertEqual(code, 0, result)
        code, result = self.run_cli('two', 'unique-5-4', '--checker-sha256', '00' * 32)
        self.assertEqual(code, 2)
        self.assertIn('checker digest', result['reason'])

    def test_independent_small_matrix_oracle_for_unique_classification(self):
        from fourthgraph.workflow.linear_certificate import _encode, _run_wasm
        rng = random.Random(18711)
        expected = bytes.fromhex('11' * 32)
        for _ in range(35):
            a,b,c,d = (rng.randrange(-5,6) for _ in range(4))
            x,y = (rng.randrange(-5,6) for _ in range(2))
            rhs0, rhs1 = a*x+b*y, c*x+d*y
            model = {'domain':{'variables':['x','y']}, 'rows':[
                {'coefficients':[{'place':'x','integer':a},{'place':'y','integer':b}], 'constant':-rhs0},
                {'coefficients':[{'place':'x','integer':c},{'place':'y','integer':d}], 'constant':-rhs1}]}
            cert = {'schema':'4thgraph.linear-q-certificate/1','model_sha256':'11'*32,'operations':[],
                    'claim':{'kind':'unique','denominator':1,'point':[x,y],'direction':[0,0]},
                    'final_rows':[[a,b,rhs0],[c,d,rhs1]]}
            result, _, _ = _run_wasm(_encode(model, expected, cert))
            self.assertEqual(result == 1, a*d-b*c != 0, (model, cert, result))

    def test_affine_with_zero_first_coefficient_and_overflow_bound(self):
        from fourthgraph.workflow.linear_certificate import _encode, _run_wasm
        expected = bytes.fromhex('22' * 32)
        model = {'domain': {'variables': ['x', 'y']}, 'rows': [
            {'coefficients': [{'place': 'x', 'integer': 0}, {'place': 'y', 'integer': 2}], 'constant': -4}]}
        cert = {'schema': '4thgraph.linear-q-certificate/1', 'model_sha256': '22' * 32, 'operations': [],
                'claim': {'kind': 'affine', 'denominator': 1, 'point': [0, 2], 'direction': [1, 0]},
                'final_rows': [[0, 2, 4]]}
        self.assertEqual(_run_wasm(_encode(model, expected, cert))[0], 3)
        cert['claim']['direction'] = [0, 0]
        self.assertEqual(_run_wasm(_encode(model, expected, cert))[0], -4)
        bounded = {'domain': {'variables': ['x', 'y']}, 'rows': [
            {'coefficients': [{'place': 'x', 'integer': 1000000}, {'place': 'y', 'integer': 0}], 'constant': 0},
            {'coefficients': [{'place': 'x', 'integer': 1000000}, {'place': 'y', 'integer': 1}], 'constant': 0}]}
        cert = {'schema': '4thgraph.linear-q-certificate/1', 'model_sha256': '22' * 32,
                'operations': [{'op': 'add', 'target': 0, 'source': 1, 'factor': 1000}],
                'claim': {'kind': 'unique', 'denominator': 1, 'point': [0, 0], 'direction': [0, 0]},
                'final_rows': [[0, 0, 0], [1000000, 1, 0]]}
        self.assertEqual(_run_wasm(_encode(bounded, expected, cert))[0], -5)


if __name__ == '__main__':
    unittest.main()
