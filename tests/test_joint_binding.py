"""Real Script replay for the narrow, offline two-sibling binding fixture."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import asm
from fourthgraph.bsv.transaction import Transaction, hash256, preimage_forkid

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / 'projects/workflow-examples/joint-binding/candidates'
FORTH = ROOT / 'projects/workflow-examples/joint-equations/forth'


def available():
    try:
        from tx_engine import Tx  # noqa: F401
        return chain_metadata()['commit'] == CONTEXT_PIN
    except Exception:
        return False


@unittest.skipUnless(available(), 'requires pinned chain-gang and dependencies')
class JointBindingTests(unittest.TestCase):
    def run_fixture(self, name, *extra, candidate=None):
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn', 'check-bound-fixture',
                   str(FORTH / 'a.fth'), str(FORTH / 'b.fth'), str(candidate or FOLDER / (name + '.json')), *extra]
        run = subprocess.run(command, cwd=ROOT, env=os.environ.copy(), text=True, capture_output=True)
        self.assertTrue(run.stdout, run.stderr)
        return run.returncode, json.loads(run.stdout)

    def test_compiled_rules_and_binding_in_one_transaction(self):
        code, result = self.run_fixture('valid')
        self.assertEqual(code, 0, result)
        self.assertEqual(result['status'], 'chain_passed')
        self.assertEqual([row['forth_passed'] for row in result['roles']], [True, True])
        self.assertEqual(result['coverage']['ordinary_authorization'], 'none')
        tx = Transaction.parse(bytes.fromhex(result['transaction_hex']))
        parent, = [Transaction.parse(bytes.fromhex(raw)) for raw in result['parent_transactions']]
        self.assertEqual([(i.txid, i.vout) for i in tx.inputs], [(parent.txid_wire(), 0), (parent.txid_wire(), 1)])
        self.assertEqual(len(tx.outputs), 1)
        self.assertEqual(tx.outputs[0].value, 9000)
        self.assertEqual(tx.outputs[0].script, bytes.fromhex('00691005000000000000000400000000000000'))
        for index, row in enumerate(result['roles']):
            preimage = preimage_forkid(tx, index, parent.outputs[index].value, asm('OP_CHECKSIG'), 0x41)
            self.assertEqual(preimage.hex(), row['preimage_hex'])
            self.assertEqual(preimage[4:36], hash256(b''.join(i.outpoint() for i in tx.inputs)))
            self.assertEqual(preimage[118:150], hash256(b''.join(o.serialize() for o in tx.outputs)))
        self.assertEqual(result['coverage']['scope'], 'offline synthetic parents; target output is unspendable')

    def test_each_guard_rejects_fresh_transaction_and_control_passes(self):
        cases = {'missing-input':'sibling', 'wrong-role':'sibling', 'different-witness':'output',
                 'wrong-position':'output', 'wrong-lock':'output', 'wrong-state':'output', 'wrong-amount':'output'}
        for name, guard in cases.items():
            with self.subTest(name=name):
                code, result = self.run_fixture(name)
                self.assertEqual(code, 1, result)
                self.assertEqual(result['status'], 'chain_rejected')
                self.assertTrue(all(row['forth_passed'] for row in result['roles']))
                tx = Transaction.parse(bytes.fromhex(result['transaction_hex']))
                for row in result['roles']:
                    index = row['vin']
                    self.assertEqual(row['preimage_hex'], preimage_forkid(tx, index, 10000, asm('OP_CHECKSIG'), 0x41).hex())
                # Recompile intentionally weakened locks and all synthetic parents;
                # this is a separate control, not the original transaction.
                code, control = self.run_fixture(name, '--diagnose-omit', guard)
                self.assertEqual(code, 0, control)
                self.assertEqual(control['status'], 'diagnostic_control_passed')
                self.assertEqual(control['coverage']['diagnostic_omitted_guard'], guard)
                self.assertNotEqual(result['parent_transactions'], control['parent_transactions'])

    def test_each_two_of_three_branch_and_semantic_negatives(self):
        root = FOLDER.parent
        c_source = ('--source-c', str(root / 'c.fth'))
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'case.json'
            for pair in ('ab', 'ac', 'bc'):
                original = json.loads((root / 'two-of-three' / (pair + '.json')).read_text())
                path.write_text(json.dumps(original))
                code, result = self.run_fixture(pair, *c_source, candidate=path)
                self.assertEqual(code, 0, result)
                self.assertEqual(result['coverage']['profile'], 'two-of-three-sibling-inputs-single-dead-end-output')
                self.assertEqual([r['port'] for r in result['roles']], ['input_' + ch for ch in pair])
                self.assertTrue(all(row['forth_passed'] for row in result['roles']))
                replacement = json.loads(json.dumps(original))
                for item in replacement['inputs']:
                    item['parent'] = 'foreign'
                path.write_text(json.dumps(replacement))
                code, unanchored = self.run_fixture(pair, *c_source, candidate=path)
                self.assertEqual(code, 0, unanchored)
                self.assertEqual(unanchored['status'], 'chain_passed')
                self.assertEqual(unanchored['parent_policy'], 'relative')
                self.assertEqual(unanchored['chain_gang_script_status'], 'passed')
                self.assertFalse(unanchored['fixture_reference']['local_match'])
                for kind, guard in (('missing', 'sibling'), ('foreign', 'sibling'),
                                    ('witness', 'output'), ('lock', 'output')):
                    case = json.loads(json.dumps(original))
                    if kind == 'missing':
                        case['inputs'].pop()
                    elif kind == 'foreign':
                        case['inputs'][1]['parent'] = 'foreign'
                    elif kind == 'witness':
                        # Each party's changed value still satisfies its own Forth rule.
                        if pair == 'bc':
                            case['inputs'][1]['witness'] = [5, 5]
                        else:
                            case['inputs'][0]['witness'] = [4, 5]
                    else:
                        case['outputs'][0]['lock'] = 'dead-end-other'
                    path.write_text(json.dumps(case))
                    with self.subTest(pair=pair, kind=kind):
                        code, rejected = self.run_fixture(pair, *c_source, candidate=path)
                        self.assertEqual(code, 1, rejected)
                        self.assertEqual(rejected['status'], 'chain_rejected')
                        self.assertTrue(all(row['forth_passed'] for row in rejected['roles']))
                        code, control = self.run_fixture(pair, *c_source, '--diagnose-omit', guard, candidate=path)
                        self.assertEqual(code, 0, control)
                        self.assertEqual(control['status'], 'diagnostic_control_passed')

    def test_extra_sibling_input_is_rejected_with_fixed_output(self):
        root = FOLDER.parent
        candidate = root / 'two-of-three/abc.json'
        c_source = ('--source-c', str(root / 'c.fth'))
        code, result = self.run_fixture('abc', *c_source, candidate=candidate)
        self.assertEqual(code, 1, result)
        self.assertTrue(all(row['forth_passed'] for row in result['roles']))
        code, control = self.run_fixture('abc', *c_source, '--diagnose-omit', 'sibling', candidate=candidate)
        self.assertEqual(code, 0, control)
        self.assertEqual(control['status'], 'diagnostic_control_passed')
        reversed_case = root / 'two-of-three/ab-reversed.json'
        code, result = self.run_fixture('ab-reversed', *c_source, candidate=reversed_case)
        self.assertEqual(code, 1, result)
        code, control = self.run_fixture('ab-reversed', *c_source, '--diagnose-omit', 'sibling', candidate=reversed_case)
        self.assertEqual(code, 0, control)
        self.assertEqual(control['status'], 'diagnostic_control_passed')

    def test_port_labels_cannot_disguise_another_vout(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'case.json'
            candidate = json.loads((FOLDER / 'valid.json').read_text())
            candidate['inputs'][0]['port'] = 'input_b'
            path.write_text(json.dumps(candidate))
            code, result = self.run_fixture('valid', candidate=path)
            self.assertEqual(code, 2)
            self.assertEqual(result['status'], 'error')
            self.assertIn('port label', result['reason'])

    def test_replacing_both_siblings_is_allowed_by_relative_policy(self):
        code, result = self.run_fixture('foreign-pair')
        self.assertEqual(code, 0, result)
        self.assertEqual(result['status'], 'chain_passed')
        self.assertEqual(result['parent_policy'], 'relative')
        self.assertEqual(result['chain_gang_script_status'], 'passed')
        self.assertFalse(result['fixture_reference']['local_match'])
        self.assertFalse(result['fixture_reference']['part_of_relative_policy'])
        self.assertEqual(result['fixture_reference']['on_chain_binding'], 'not_established')
        claimed_parent = result['roles'][0]['actual_prevout'].split(':')[0]
        code, denied = self.run_fixture('foreign-pair', '--parent-policy', 'anchored',
                                        '--expected-parent', claimed_parent)
        self.assertEqual(code, 2, denied)
        self.assertEqual(denied['status'], 'compile_rejected')
        self.assertFalse(denied['expected_parent']['trusted'])
        self.assertEqual(denied['candidate'], 'not_read')


class ParentBindingDiagnosisTests(unittest.TestCase):
    def run_diagnostic(self, *extra):
        # The candidate intentionally does not exist: an unsupported anchored
        # build must fail before looking at a caller's proposed transaction.
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn', 'check-bound-fixture',
                   str(FORTH / 'a.fth'), str(FORTH / 'b.fth'), '/nonexistent/candidate.json',
                   '--parent-policy', 'anchored', *extra]
        run = subprocess.run(command, cwd=ROOT, env=os.environ.copy(), text=True, capture_output=True)
        self.assertTrue(run.stdout, run.stderr)
        return run.returncode, json.loads(run.stdout)

    def test_anchored_policy_fails_closed_even_with_caller_selected_txid(self):
        for extra in ((), ('--expected-parent', '11' * 32)):
            with self.subTest(extra=extra):
                code, result = self.run_diagnostic(*extra)
                self.assertEqual(code, 2, result)
                self.assertEqual(result['status'], 'compile_rejected')
                self.assertEqual(result['candidate'], 'not_read')
                self.assertEqual(result['parent_policy'], 'anchored')
                self.assertFalse(result['expected_parent']['trusted'])
                self.assertEqual(result['expected_parent']['on_chain_binding'], 'not_established')
                self.assertEqual({d['code'] for d in result['diagnostics']},
                                 {'designated_parent_not_enforced', 'trusted_anchor_not_established'})
                self.assertEqual(result['relative_backend']['status'], 'compiled_only_not_an_anchored_artifact')

    def test_invalid_txid_and_guard_bypass_are_rejected(self):
        for extra in (('--expected-parent', 'not-a-txid'), ('--diagnose-omit', 'sibling')):
            code, result = self.run_diagnostic(*extra)
            self.assertEqual(code, 2, result)
            self.assertEqual(result['status'], 'error')


if __name__ == '__main__':
    unittest.main()
