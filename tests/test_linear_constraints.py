"""Exact source-derived affine rows, Z/Q scope and candidate identities."""
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fourthgraph.workflow.linear_constraints import check

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'projects/workflow-examples/joint-linear'
QUADRATIC = ROOT / 'projects/workflow-examples/joint-quadratic'


class LinearConstraintTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix='4thgraph-linear-')
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / 'example'
        shutil.copytree(EXAMPLE, self.folder)

    def run_cli(self, spec, candidate=None, *, domain='integer', extra=()):
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn', 'evaluate-linear',
                   str(self.folder / (spec + '.json'))]
        if candidate is not None:
            command.append(str(candidate if isinstance(candidate, Path) else self.folder / 'candidates' / (candidate + '.json')))
        command += ['--domain', domain, *map(str, extra)]
        run = subprocess.run(command, cwd=ROOT, env=os.environ.copy(), text=True, capture_output=True)
        self.assertTrue(run.stdout, run.stderr)
        return run.returncode, json.loads(run.stdout)

    def test_bounded_integer_script_and_source_derived_coefficients(self):
        code, valid = self.run_cli('two', 'valid-z')
        self.assertEqual(code, 0, valid)
        self.assertEqual([r['accepted'] for r in valid['results']], [True, True])
        self.assertTrue(all(r['forth_compiled_script_executed'] for r in valid['results']))
        rows = valid['linear_model']['rows']
        self.assertEqual([[v['integer'] for v in row['coefficients']] for row in rows], [[1, 1], [2, 1]])
        self.assertEqual([r['constant'] for r in rows], [-9, -14])
        for port in ('x', 'y'):
            self.assertEqual(next(p['place'] for p in valid['source_model']['rules'][0]['inputs'] if p['port'] == port),
                             next(p['place'] for p in valid['source_model']['rules'][1]['inputs'] if p['port'] == port))
        self.assertEqual(valid['linear_model']['domain']['kind'], 'bounded_integers')
        self.assertIn('host only', valid['linear_model']['domain']['range_enforcement'])
        code, only_a = self.run_cli('two', 'a-only-z')
        self.assertEqual(code, 1, only_a)
        self.assertEqual([r['accepted'] for r in only_a['results']], [True, False])
        self.assertEqual([r['linear_residual'] for r in only_a['results']], [0, -1])

    def test_integer_receipt_hashes_the_single_candidate_read(self):
        candidate = self.folder / 'candidates/valid-z.json'
        expected = sha256(candidate.read_bytes()).hexdigest()
        with patch.object(Path, 'open', autospec=True, side_effect=Path.open) as opened:
            report, code = check(self.folder / 'two.json', candidate, 'integer')
        self.assertEqual(code, 0, report)
        self.assertEqual(report['evidence']['candidate_sha256'], expected)
        self.assertEqual(sum(call.args[0] == candidate for call in opened.call_args_list), 1)

    def test_rational_candidate_and_no_division_from_source(self):
        code, report = self.run_cli('b3', 'fraction-q', domain='rational')
        self.assertEqual(code, 0, report)
        self.assertEqual(report['candidate_values'], {'shared_x':'5/2', 'shared_y':'13/2'})
        self.assertEqual([r['scaled_residual'] for r in report['results']], [0, 0])
        self.assertTrue(all(not r['rational_script_executed'] for r in report['results']))
        self.assertEqual(report['linear_model']['domain']['kind'], 'unbounded_rationals')
        self.assertFalse(report['linear_model']['rational_scaling']['division_in_check'])
        rows = report['linear_model']['rows']
        self.assertEqual([[v['integer'] for v in row['coefficients']] for row in rows], [[1, 1], [3, 1]])
        self.assertEqual([r['scaled_equation']['denominator_coefficient'] for r in rows], [-9, -14])
        self.assertEqual([r['scaled_equation']['comparison'] for r in rows], ['equals_zero', 'equals_zero'])
        # Independently interpret the original Formula DAG with Fraction values;
        # the emitted affine checks must be equivalent to source expressions.
        numerator = {'shared_x': 5, 'shared_y': 13}
        for source_rule, row, result in zip(report['source_model']['rules'], rows, report['results'], strict=True):
            params = {p['name']: p['metadata']['value'] for p in report['source_model']['graph']['places']
                      if p['metadata']['kind'] == 'parameter'}
            nodes = []
            for index, node in enumerate(source_rule['ir']['steps']):
                op = node['op']
                if op == 'input':
                    place = source_rule['inputs'][index]['place']
                    value = Fraction(params[place]) if place in params else Fraction(numerator[place], 2)
                elif op == 'literal':
                    value = Fraction(node['literal'])
                else:
                    left, right = (nodes[i] for i in node['args'])
                    value = {'int+': lambda: left + right, 'int-': lambda: left - right,
                             'int*': lambda: left * right}[op]()
                nodes.append(value)
            self.assertEqual(nodes[source_rule['ir']['returns'][0]] * 2, result['scaled_residual'])
        code, result = self.run_cli('b3', 'fraction-q', domain='integer')
        self.assertEqual(code, 2)
        self.assertEqual(result['status'], 'error')
        code, mismatch = self.run_cli('b3', 'valid-z')
        self.assertEqual(code, 1, mismatch)
        self.assertEqual([r['accepted'] for r in mismatch['results']], [True, False])

    def test_q_scope_is_not_the_bounded_integer_domain_or_completeness(self):
        code, report = self.run_cli('single', 'single-outside-q', domain='rational')
        self.assertEqual(code, 0, report)
        self.assertEqual(report['candidate_values'], {'shared_x':'100', 'shared_y':'-91'})
        self.assertEqual(report['linear_model']['domain']['completeness'], 'not computed or certified')
        self.assertEqual(len(report['results']), 1)
        self.assertEqual(report['linear_model']['domain']['kind'], 'unbounded_rationals')
        path = self.folder / 'outside-z.json'
        path.write_text(json.dumps({'values': {'shared_x':100, 'shared_y':-91}}))
        code, result = self.run_cli('single', path)
        self.assertEqual(code, 2)
        self.assertIn('outside declared variable domain', result['reason'])

    def test_positive_common_denominator_and_integral_encoding(self):
        for denominator in (0, -2, True, 1.5):
            with self.subTest(denominator=denominator):
                path = self.folder / 'candidate.json'
                path.write_text(json.dumps({'denominator':denominator, 'numerators':{'shared_x':5,'shared_y':13}}))
                code, result = self.run_cli('b3', path, domain='rational')
                self.assertEqual(code, 2)
                self.assertEqual(result['status'], 'error')
        code, result = self.run_cli('b3', 'wrong-q', domain='rational')
        self.assertEqual(code, 1, result)
        self.assertEqual([r['accepted'] for r in result['results']], [True, False])

    def test_candidate_rule_parameter_and_domain_receipts_do_not_mix(self):
        code, original = self.run_cli('two', 'valid-z')
        self.assertEqual(code, 0, original)
        receipt = self.folder / 'receipt.json'
        receipt.write_text(json.dumps(original))
        code, same = self.run_cli('two', 'valid-z', extra=('--receipt', receipt))
        self.assertEqual(code, 0, same)
        self.assertEqual(same['receipt_check'], 'matched')
        code, changed = self.run_cli('two', 'a-only-z', extra=('--receipt', receipt))
        self.assertEqual(code, 2, changed)
        self.assertEqual(changed['status'], 'evidence_mismatch')
        code, changed = self.run_cli('b3', 'valid-z', extra=('--receipt', receipt))
        self.assertEqual(code, 2, changed)
        self.assertEqual(changed['status'], 'evidence_mismatch')
        code, changed = self.run_cli('b3', 'fraction-q', domain='rational', extra=('--receipt', receipt))
        self.assertEqual(code, 2, changed)
        self.assertEqual(changed['status'], 'evidence_mismatch')
        spec = json.loads((self.folder / 'two.json').read_text())
        next(p for p in spec['graph']['places'] if p['name'] == 'b_total')['metadata']['value'] = 15
        (self.folder / 'parameter.json').write_text(json.dumps(spec))
        code, changed = self.run_cli('parameter', 'valid-z', extra=('--receipt', receipt))
        self.assertEqual(code, 2, changed)
        self.assertEqual(changed['status'], 'evidence_mismatch')
        forged = deepcopy(original)
        forged['results'][1] = self.run_cli('two', 'a-only-z')[1]['results'][1]
        receipt.write_text(json.dumps(forged))
        code, changed = self.run_cli('two', 'valid-z', extra=('--receipt', receipt))
        self.assertEqual(code, 2, changed)
        self.assertEqual(changed['status'], 'evidence_mismatch')
        code, z = self.run_cli('two', extra=('--describe',))
        code2, q = self.run_cli('two', domain='rational', extra=('--describe',))
        self.assertEqual((code,code2), (0,0))
        self.assertNotEqual(z['linear_model_sha256'], q['linear_model_sha256'])
        self.assertEqual(z['linear_model']['source_model_sha256'], q['linear_model']['source_model_sha256'])

    def test_nonlinear_formula_is_not_misreported_as_linear(self):
        shutil.copytree(QUADRATIC, self.folder / 'quad')
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn', 'evaluate-linear',
                   str(self.folder / 'quad/two.json'), '--domain', 'rational', '--describe']
        run = subprocess.run(command, cwd=ROOT, env=os.environ.copy(), text=True, capture_output=True)
        self.assertEqual(run.returncode, 2)
        self.assertIn('not affine', json.loads(run.stdout)['reason'])


if __name__ == '__main__':
    unittest.main()
