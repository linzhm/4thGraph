"""Check ID-bound, order-independent complex-root certificates in WASM."""
from copy import deepcopy
import importlib.util
from itertools import product
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.workflow.complex_quadratic import describe
from fourthgraph.workflow.formula_constraints import _digest
from fourthgraph.workflow.gaussian_certificate import verify
from fourthgraph.workflow.path_verify import PathError


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'projects/workflow-examples/joint-complex-quadratic'


def example(name='two', domain='complex'):
    _, model, _, _ = describe(EXAMPLE / (name + '.json'), domain)
    digest = _digest(model)
    rules = [{'name': 'A', 'roots': [[0, 1], [0, -1]]}]
    if name == 'two':
        rules.append({'name': 'B', 'roots': [[0, 1], [1, 0]]})
    common = ([[0, 1], [0, -1]] if name == 'a' else [[0, 1]]) if domain == 'complex' else []
    return model, {'schema': '4thgraph.gaussian-roots/1', 'model_sha256': digest,
                   'rules': rules, 'intersection': common}, digest


@unittest.skipUnless(importlib.util.find_spec('wasmtime'), 'requires Python wasmtime')
class GaussianCertificateOrderTests(unittest.TestCase):
    def test_reordered_fixed_certificate_through_actual_cli(self):
        model, original, digest = example()
        reordered = deepcopy(original)
        reordered['rules'].reverse()
        for item in reordered['rules']:
            item['roots'].reverse()
        with TemporaryDirectory(prefix='4thgraph-gaussian-order-') as directory:
            folder = Path(directory)
            outputs = []
            for index, cert in enumerate((original, reordered)):
                path = folder / f'certificate-{index}.json'
                path.write_text(json.dumps(cert), encoding='utf-8')
                run = subprocess.run(
                    [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn',
                     'verify-complex-quadratic', str(EXAMPLE / 'two.json'), str(path),
                     '--domain', 'complex', '--expected-model-sha256', digest],
                    cwd=ROOT, env=os.environ.copy(), text=True, capture_output=True, timeout=30)
                self.assertTrue(run.stdout, run.stderr)
                report = json.loads(run.stdout)
                self.assertEqual(run.returncode, 0, report)
                self.assertEqual(report['status'], 'verified')
                self.assertEqual(report['checker']['backend'], 'wasmtime')
                outputs.append(report)
            self.assertEqual(outputs[0]['normalized_result'], outputs[1]['normalized_result'])
            self.assertNotEqual(outputs[0]['certificate_sha256'], outputs[1]['certificate_sha256'])
            self.assertEqual(outputs[0]['model_sha256'], _digest(model))

    def test_rule_and_root_submission_order_have_same_wasm_verified_normal_form(self):
        model, original, digest = example()
        reference, code = verify(model, original, digest)
        self.assertEqual(code, 0, reference)
        self.assertEqual(reference['status'], 'verified')
        self.assertEqual(reference['checker']['backend'], 'wasmtime')
        self.assertEqual(reference['checker']['host_imports'], 0)
        normal = reference['normalized_result']
        self.assertEqual(normal, {'rules': [{'name': 'A', 'roots': [[0, 1], [0, -1]]},
                                            {'name': 'B', 'roots': [[1, 0], [0, 1]]}],
                                  'intersection': [[0, 1]]})
        for swap_rules, swap_a, swap_b in product((False, True), repeat=3):
            with self.subTest(swap_rules=swap_rules, swap_a=swap_a, swap_b=swap_b):
                certificate = deepcopy(original)
                if swap_a:
                    certificate['rules'][0]['roots'].reverse()
                if swap_b:
                    certificate['rules'][1]['roots'].reverse()
                if swap_rules:
                    certificate['rules'].reverse()
                result, code = verify(model, certificate, digest)
                self.assertEqual(code, 0, result)
                self.assertEqual(result['status'], 'verified')
                self.assertEqual(result['normalized_result'], normal)
                self.assertEqual(result['intersection'], [[0, 1]])
        # A has two common roots: their submitted order must not leak into
        # either the canonical intersection or per-rule root list.
        model, cert, digest = example('a')
        first, code = verify(model, cert, digest)
        self.assertEqual(code, 0, first)
        cert['rules'][0]['roots'].reverse()
        cert['intersection'].reverse()
        second, code = verify(model, cert, digest)
        self.assertEqual(code, 0, second)
        self.assertEqual(first['normalized_result'], second['normalized_result'])
        self.assertEqual(second['intersection'], [[0, 1], [0, -1]])

    def test_ids_are_required_unique_and_bound_to_their_own_equations(self):
        model, original, digest = example()
        cases = []
        missing = deepcopy(original)
        missing['rules'].pop()
        cases.append(missing)
        duplicate = deepcopy(original)
        duplicate['rules'][1]['name'] = 'A'
        cases.append(duplicate)
        unknown = deepcopy(original)
        unknown['rules'][1]['name'] = 'C'
        cases.append(unknown)
        extra = deepcopy(original)
        extra['rules'].append({'name': 'C', 'roots': [[0, 1], [0, -1]]})
        cases.append(extra)
        omitted_root = deepcopy(original)
        omitted_root['rules'][0]['roots'].pop()
        cases.append(omitted_root)
        for certificate in cases:
            with self.subTest(certificate=certificate), self.assertRaises(PathError):
                verify(model, certificate, digest)
        # Correct identifiers attached to each other's roots are not an
        # ordering change: each row must satisfy its own source polynomial.
        wrong_binding = deepcopy(original)
        wrong_binding['rules'][0]['roots'], wrong_binding['rules'][1]['roots'] = (
            wrong_binding['rules'][1]['roots'], wrong_binding['rules'][0]['roots'])
        report, code = verify(model, wrong_binding, digest)
        self.assertEqual(code, 1, report)
        self.assertEqual(report['status'], 'rejected')
        self.assertIsNone(report['intersection'])
        self.assertIsNone(report['normalized_result'])

    def test_duplicate_missing_or_wrong_roots_and_domain_replay_never_verify(self):
        model, original, digest = example()
        for change in ('duplicate_root', 'wrong_root', 'omit_common', 'duplicate_common'):
            certificate = deepcopy(original)
            if change == 'duplicate_root':
                certificate['rules'][0]['roots'][1] = [0, 1]
            elif change == 'wrong_root':
                certificate['rules'][1]['roots'][1] = [1, 1]
            elif change == 'omit_common':
                certificate['intersection'] = []
            else:
                certificate['intersection'].append([0, 1])
            with self.subTest(change=change):
                report, code = verify(model, certificate, digest)
                self.assertNotEqual(code, 0, report)
                self.assertEqual(report['status'], 'rejected')
                self.assertIsNone(report['normalized_result'])
        real_model, _, real_digest = example(domain='real')
        report, code = verify(real_model, original, real_digest)
        self.assertEqual(code, 1, report)
        self.assertEqual(report['reason'], 'certificate_model_mismatch')
        self.assertIsNone(report['normalized_result'])

    def test_large_root_is_unsupported_not_a_proven_empty_set(self):
        model, original, digest = example()
        certificate = deepcopy(original)
        certificate['rules'][0]['roots'][0] = [0, 1 << 40]
        report, code = verify(model, certificate, digest)
        self.assertNotEqual(code, 0, report)
        self.assertEqual(report['status'], 'unsupported')
        self.assertIsNone(report['intersection'])
        self.assertIsNone(report['normalized_result'])


if __name__ == '__main__':
    unittest.main()
