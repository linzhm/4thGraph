"""CLI coverage for explicitly wired, source-bound Forth formula constraints."""
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'projects/workflow-examples/joint-quadratic'


class FormulaConstraintTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix='4thgraph-formulas-')
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / 'example'
        shutil.copytree(EXAMPLE, self.folder)

    def run_cli(self, spec, candidate='valid', *extra, candidate_path=None):
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn', 'evaluate-formulas',
                   str(self.folder / (spec + '.json')),
                   str(candidate_path or self.folder / 'candidates' / (candidate + '.json')), *map(str, extra)]
        run = subprocess.run(command, cwd=ROOT, env=os.environ.copy(), text=True, capture_output=True)
        self.assertTrue(run.stdout, run.stderr)
        return run.returncode, json.loads(run.stdout)

    def test_actual_forth_and_script_each_party_and_parameters(self):
        cases = [('two', 'valid', 0, [('A', True, 0), ('B', True, 0)]),
                 ('two', 'only_a', 1, [('A', True, 0), ('B', False, -4)]),
                 ('two-m6', 'valid', 1, [('A', False, -1), ('B', True, 0)])]
        for spec, candidate, expected, verdicts in cases:
            with self.subTest(spec=spec, candidate=candidate):
                code, result = self.run_cli(spec, candidate)
                self.assertEqual(code, expected, result)
                self.assertEqual([(r['party'], r['accepted'], r['residual']) for r in result['results']], verdicts)
                self.assertTrue(all(r['forth_compiled_script_executed'] for r in result['results']))
                self.assertEqual(result['model']['domain_enforcement'], 'host checked; emitted predicate has no input range guards')
        _, report = self.run_cli('two')
        a, b = report['model']['rules']
        self.assertEqual([s['op'] for s in a['ir']['steps']], ['input', 'input', 'input', 'int*', 'int*', 'int+', 'int-'])
        self.assertEqual([s['op'] for s in b['ir']['steps']], ['input', 'input', 'input', 'int*', 'int-'])
        self.assertEqual(a['ir']['acceptance']['operation'], 'equals_zero')
        self.assertEqual(a['inputs'][0]['formula_bounds_inclusive'], [-1000, 1000])

    def test_describe_exports_the_same_source_bound_model_without_candidate(self):
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn', 'evaluate-formulas',
                   str(self.folder / 'two.json'), '--describe']
        run = subprocess.run(command, cwd=ROOT, env=os.environ.copy(), text=True, capture_output=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        description = json.loads(run.stdout)
        _, checked = self.run_cli('two')
        self.assertEqual(description['status'], 'compiled')
        self.assertEqual(description['candidate'], 'not_evaluated')
        self.assertEqual(description['model_sha256'], checked['model_sha256'])
        self.assertEqual(description['model'], checked['model'])

    def test_add_c_filters_without_changing_a_or_b(self):
        _, two = self.run_cli('two', 'swap')
        code, three = self.run_cli('three', 'swap')
        self.assertEqual(code, 1, three)
        self.assertEqual([r['accepted'] for r in three['results']], [True, True, False])
        self.assertEqual(three['results'][2]['residual'], -2)
        for a, b in zip(two['model']['rules'], three['model']['rules'][:2], strict=True):
            self.assertEqual(a, b)
        code, three_valid = self.run_cli('three')
        self.assertEqual(code, 0, three_valid)
        self.assertEqual([r['accepted'] for r in three_valid['results']], [True, True, True])
        self.assertNotEqual(two['model_sha256'], three['model_sha256'])

    def test_same_named_ports_are_not_shared_without_same_place(self):
        _, original = self.run_cli('two')
        receipt = self.folder / 'shared-receipt.json'
        receipt.write_text(json.dumps(original))
        spec = json.loads((self.folder / 'two.json').read_text())
        for suffix in ('x', 'y'):
            place = deepcopy(next(p for p in spec['graph']['places'] if p['name'] == 'shared_' + suffix))
            place['name'] = 'b_' + suffix
            spec['graph']['places'].append(place)
            arc = next(a for a in spec['graph']['transitions'][1]['inputs'] if a['name'] == suffix)
            arc['place'] = place['name']
        (self.folder / 'unwired.json').write_text(json.dumps(spec))
        code, result = self.run_cli('unwired')
        self.assertEqual(code, 2)
        self.assertIn('must_share ports', result['reason'])
        # If the author does not require sharing, the two independent inputs
        # stay independent even when their port names happen to be x and y.
        spec['must_share'] = []
        (self.folder / 'unwired.json').write_text(json.dumps(spec))
        candidate = self.folder / 'unwired-values.json'
        candidate.write_text(json.dumps({'values': {'shared_x': 2, 'shared_y': 1, 'b_x': 1, 'b_y': 2}}))
        code, result = self.run_cli('unwired', candidate_path=candidate)
        self.assertEqual(code, 0, result)
        self.assertEqual({w['port'] for w in result['wiring_warnings']}, {'x', 'y'})
        self.assertEqual([r['accepted'] for r in result['results']], [True, True])
        self.assertNotEqual(result['results'][0]['arguments'][0]['place'], result['results'][1]['arguments'][0]['place'])
        code, mismatch = self.run_cli('unwired', 'valid', '--receipt', receipt, candidate_path=candidate)
        self.assertEqual(code, 2, mismatch)
        self.assertEqual(mismatch['status'], 'evidence_mismatch')

    def test_old_receipt_cannot_be_reused_for_different_parameters_or_source(self):
        code, original = self.run_cli('two')
        self.assertEqual(code, 0, original)
        receipt = self.folder / 'receipt.json'
        receipt.write_text(json.dumps(original))
        code, same = self.run_cli('two', 'valid', '--receipt', receipt)
        self.assertEqual(code, 0, same)
        self.assertEqual(same['receipt_check'], 'matched')
        modified = deepcopy(original)
        modified['results'][0]['accepted'] = False
        receipt.write_text(json.dumps(modified))
        code, tampered = self.run_cli('two', 'valid', '--receipt', receipt)
        self.assertEqual(code, 2, tampered)
        self.assertEqual(tampered['status'], 'evidence_mismatch')
        receipt.write_text(json.dumps(original))
        code, changed_parameter = self.run_cli('two-m6', 'valid', '--receipt', receipt)
        self.assertEqual(code, 2, changed_parameter)
        self.assertEqual(changed_parameter['status'], 'evidence_mismatch')
        source = self.folder / 'forth/b.fth'
        source.write_text(source.read_text().replace('x y int* n int-', 'x y int+ n int-'))
        code, changed_rule = self.run_cli('two', 'valid', '--receipt', receipt)
        self.assertEqual(code, 2, changed_rule)
        self.assertEqual(changed_rule['status'], 'evidence_mismatch')
        self.assertNotEqual(original['model_sha256'], changed_rule['model_sha256'])
        self.assertNotEqual(original['model']['rules'][1]['source_sha256'], changed_rule['model']['rules'][1]['source_sha256'])

    def test_bounds_types_and_nonpolynomial_formula_fail_closed(self):
        code, result = self.run_cli('two', 'outside')
        self.assertEqual(code, 2)
        self.assertIn('outside declared variable domain', result['reason'])
        path = self.folder / 'bool-candidate.json'
        path.write_text(json.dumps({'values': {'shared_x': True, 'shared_y': 1}}))
        code, result = self.run_cli('two', candidate_path=path)
        self.assertEqual(code, 2)
        self.assertIn('signed 64-bit', result['reason'])
        source = self.folder / 'forth/b.fth'
        source.write_text(source.read_text().replace('x y int* n int-', 'x x int* 3 int-rem'))
        code, result = self.run_cli('two')
        self.assertEqual(code, 2)
        self.assertIn('cannot be exported as an exact polynomial', result['reason'])

    def test_multiple_variables_and_two_rules_owned_by_one_party(self):
        source = self.folder / 'forth/a.fth'
        source.write_text(source.read_text() + '''\nformula: triple ( variable variable variable parameter -- residual ) {: x y z m :}
    x y int+ z int+ m int- ;\n''')
        spec = json.loads((self.folder / 'two.json').read_text())
        spec['graph']['places'].append({'name': 'shared_z', 'type': 'cell',
                                        'metadata': {'kind': 'variable', 'min': -10, 'max': 10}})
        spec['graph']['transitions'].append({'name':'triple_a','word':'triple',
            'inputs':[{'name':'x','place':'shared_x','type':'cell'}, {'name':'y','place':'shared_y','type':'cell'},
                      {'name':'z','place':'shared_z','type':'cell'}, {'name':'m','place':'a_m','type':'cell'}],
            'outputs':[], 'metadata':{'party':'A','source':'forth/a.fth','arguments':['x','y','z','m'],'accept':'zero'}})
        (self.folder / 'multi.json').write_text(json.dumps(spec))
        candidate = self.folder / 'multi-values.json'
        candidate.write_text(json.dumps({'values': {'shared_x': 2, 'shared_y': 1, 'shared_z': 2}}))
        code, result = self.run_cli('multi', candidate_path=candidate)
        self.assertEqual(code, 0, result)
        self.assertEqual([r['party'] for r in result['results']], ['A', 'B', 'A'])
        self.assertEqual(len(result['model']['rules'][2]['inputs']), 4)
        self.assertEqual(result['results'][2]['residual'], 0)


if __name__ == '__main__':
    unittest.main()
