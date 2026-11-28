"""CLI tests of compiled Forth rules and the separate cross-input gaps."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.transaction import Transaction

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'projects/workflow-examples/joint-equations'


def engine_available():
    try:
        from tx_engine import Tx  # noqa: F401
        return chain_metadata()['commit'] == CONTEXT_PIN
    except Exception:
        return False


@unittest.skipUnless(engine_available(), 'requires pinned chain-gang and dependencies')
class JointFixtureTests(unittest.TestCase):
    def run_fixture(self, name, *, spec=None, candidate=None, optimization='safe'):
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn', 'check-joint-fixture',
                   str(spec or EXAMPLE / 'spec.json'), str(candidate or EXAMPLE / 'candidates' / (name + '.json')),
                   '--optimization', optimization]
        process = subprocess.run(command, cwd=ROOT, env=os.environ.copy(), text=True, capture_output=True)
        self.assertTrue(process.stdout, process.stderr)
        return process.returncode, json.loads(process.stdout)

    def test_shared_candidate_compiles_and_executes_both(self):
        for optimization in ('baseline', 'safe', 'stack'):
            with self.subTest(optimization=optimization):
                code, report = self.run_fixture('valid', optimization=optimization)
                self.assertEqual(code, 0, report)
                self.assertEqual(report['status'], 'local_candidate_passed')
                self.assertEqual(report['cpn']['input_ports'], ['input_a', 'input_b'])
                self.assertEqual(report['cpn']['output_port'], 'joint_output')
                self.assertFalse(report['on_chain_joint_assertion_verified'])
                self.assertTrue(report['shared_witness']['local_match'])
                self.assertTrue(report['output_binding']['local_match'])
                self.assertEqual([r['forth_passed'] for r in report['inputs']], [True, True])
                self.assertEqual([r['development_script_passed'] for r in report['inputs']], [True, True])
                self.assertEqual([r['chain_gang_standalone']['status'] for r in report['inputs']], ['passed', 'passed'])
                self.assertEqual(report['transaction']['chain_gang']['status'], 'passed')
                tx = Transaction.parse(bytes.fromhex(report['transaction']['raw_hex']))
                for index, row in enumerate(report['inputs']):
                    parent = Transaction.parse(bytes.fromhex(row['parent_tx_hex']))
                    self.assertEqual(tx.inputs[index].txid, parent.txid_wire())
                    self.assertEqual(parent.outputs[0].script.hex(), row['script_hex'])
                    self.assertEqual(row['witness'], {'x': 5, 'y': 4})
                    self.assertEqual(report['output_binding']['ports'][index]['on_chain_binding'], 'not_established')
                    self.assertEqual(report['output_binding']['ports'][index]['actual_outpoint'], tx.txid() + ':0')
                    self.assertEqual(report['output_binding']['ports'][index]['actual_script_hex'], '51')

    def test_locally_invalid_candidates_and_chain_gap(self):
        cases = {
            'different-witness': ('passed', False, True, [True, True]),
            'only-a': ('rejected', True, True, [True, False]),
            'split-output': ('passed', True, False, [True, True]),
            'missing-input': ('passed', False, False, [True]),
            'wrong-lock': ('passed', True, False, [True, True]),
        }
        for name, (chain, shared, binding, forth) in cases.items():
            with self.subTest(name=name):
                code, report = self.run_fixture(name)
                self.assertEqual(code, 1, report)
                self.assertEqual(report['status'], 'local_candidate_rejected')
                self.assertEqual(report['transaction']['chain_gang']['status'], chain)
                self.assertEqual(report['shared_witness']['local_match'], shared)
                self.assertEqual(report['output_binding']['local_match'], binding)
                self.assertEqual([x['forth_passed'] for x in report['inputs']], forth)
                self.assertEqual([x['chain_gang_standalone']['status'] for x in report['inputs']],
                                 ['passed' if value else 'rejected' for value in forth])
                self.assertFalse(report['on_chain_joint_assertion_verified'])
                if name == 'missing-input':
                    self.assertEqual(report['required_inputs']['missing_ports'], ['input_b'])
                    self.assertEqual(report['output_binding']['ports'][1]['port'], 'input_b')
                    self.assertIsNone(report['output_binding']['ports'][1]['vin'])

    def test_mismatched_cpn_port_is_rejected(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp) / 'joint'
            shutil.copytree(EXAMPLE, folder)
            path = folder / 'spec.json'
            spec = json.loads(path.read_text())
            spec['graph']['transitions'][0]['inputs'][1]['name'] = 'another_port'
            path.write_text(json.dumps(spec))
            code, report = self.run_fixture('valid', spec=path)
            self.assertEqual(code, 2)
            self.assertIn('CPN ports', report['reason'])

    def test_change_only_b_rule_without_changing_spec_or_assembler(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            shutil.copytree(EXAMPLE, folder / 'joint')
            example = folder / 'joint'
            original_spec = (example / 'spec.json').read_bytes()
            _, baseline = self.run_fixture('valid')
            b = example / 'forth/b.fth'
            b.write_text(b.read_text().replace('14 =', '15 ='))
            code, rejected = self.run_fixture('valid', spec=example / 'spec.json', candidate=example / 'candidates/valid.json')
            self.assertEqual(code, 1, rejected)
            self.assertEqual([row['forth_passed'] for row in rejected['inputs']], [True, False])
            self.assertEqual(rejected['inputs'][0]['script_sha256'], baseline['inputs'][0]['script_sha256'])
            self.assertNotEqual(rejected['inputs'][1]['script_sha256'], baseline['inputs'][1]['script_sha256'])
            candidate = json.loads((example / 'candidates/valid.json').read_text())
            for row in candidate['inputs']:
                row['witness'] = {'x': 6, 'y': 3}
            new_candidate = example / 'changed-candidate.json'
            new_candidate.write_text(json.dumps(candidate))
            code, accepted = self.run_fixture('valid', spec=example / 'spec.json', candidate=new_candidate)
            self.assertEqual(code, 0, accepted)
            self.assertEqual(accepted['transaction']['chain_gang']['status'], 'passed')
            self.assertEqual((example / 'spec.json').read_bytes(), original_spec)


if __name__ == '__main__':
    unittest.main()
