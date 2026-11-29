"""Offline source -> Forth -> WASM -> transaction -> chain-gang replay."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import asm, encode_num, push
from fourthgraph.bsv.transaction import Transaction, preimage_forkid
from fourthgraph.workflow.protocol import BINDING_CODE, FLAG

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / 'projects/workflow-examples/joint-linear/two.json'
MODEL_ID = '59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b'
GFORTH = os.environ.get('GFORTH', 'gforth')


def dependencies_available():
    try:
        import wasmtime  # noqa: F401
        import tx_engine  # noqa: F401
        return bool(shutil.which(GFORTH)) and chain_metadata()['commit'] == CONTEXT_PIN
    except Exception:
        return False


@unittest.skipUnless(dependencies_available(), 'requires Gforth, Wasmtime, and pinned chain-gang')
class LinearTransactionReplayTests(unittest.TestCase):
    def invoke(self, *extra):
        return self.invoke_model(MODEL, MODEL_ID, *extra)

    def invoke_model(self, model, digest, *extra):
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn',
                   'replay-linear-transaction', str(model),
                   '--expected-model-sha256', digest, '--gforth', GFORTH, *map(str, extra)]
        run = subprocess.run(command, cwd=ROOT, env=os.environ.copy(), text=True,
                             capture_output=True, timeout=60)
        self.assertTrue(run.stdout, run.stderr)
        return run.returncode, json.loads(run.stdout)

    def assert_fresh_script_inputs(self, replay, expected_witness, expected_output=None):
        tx = Transaction.parse(bytes.fromhex(replay['transaction_hex']))
        parents = [Transaction.parse(bytes.fromhex(raw)) for raw in replay['parent_transactions']]
        self.assertEqual(len(tx.inputs), 2)
        self.assertEqual(len(parents), 1)
        parent = parents[0]
        self.assertEqual([(row.txid, row.vout) for row in tx.inputs],
                         [(parent.txid_wire(), 0), (parent.txid_wire(), 1)])
        state = expected_witness if expected_output is None else expected_output
        state_bytes = b''.join(value.to_bytes(8, 'little') for value in state)
        self.assertEqual(len(tx.outputs), 1)
        self.assertEqual(tx.outputs[0].value, 9000)
        self.assertEqual(tx.outputs[0].script, asm('OP_0 OP_VERIFY') + push(state_bytes))
        for index, role in enumerate(replay['roles']):
            self.assertEqual(role['witness'], expected_witness)
            # The input and output mutations must be signed against this very
            # transaction. Rejection due to a stale preimage is not evidence.
            actual = preimage_forkid(tx, index, parent.outputs[index].value, BINDING_CODE, FLAG)
            self.assertEqual(role['preimage_hex'], actual.hex())
            self.assertEqual(tx.inputs[index].script,
                             b''.join(push(encode_num(v)) for v in expected_witness) + push(actual))
        return tx, parents

    def test_forth_wasm_and_script_replay_of_the_actual_solution(self):
        from fourthgraph.bsv.chain_gang import validate_at_heights

        code, report = self.invoke()
        self.assertEqual(code, 0, report)
        self.assertEqual(report['status'], 'chain_passed')
        solver = report['solver']
        self.assertEqual(solver['status'], 'solution_verified')
        self.assertEqual(solver['solver']['backend'], 'gforth')
        self.assertEqual(solver['model_sha256'], MODEL_ID)
        self.assertEqual(solver['certificate']['claim']['point'], [5, 4])
        self.assertEqual(solver['certificate']['claim']['denominator'], 1)
        verified = solver['verification']['completeness_check']
        self.assertEqual(verified['classification'], 'unique')
        self.assertEqual(verified['checker']['backend'], 'wasmtime')
        self.assertEqual(verified['checker']['host_imports'], 0)
        replay = report['transaction_replay']
        self.assertEqual(replay['status'], 'chain_passed')
        self.assertEqual(replay['parent_policy'], 'relative')
        self.assertEqual(replay['chain_gang']['commit'], CONTEXT_PIN)
        self.assertEqual(replay['coverage']['ordinary_authorization'], 'none')
        candidate = report['candidate']
        self.assertEqual([item['witness'] for item in candidate['inputs']], [[5, 4], [5, 4]])
        self.assertEqual(candidate['outputs'][0]['state'], [5, 4])
        self.assertEqual([row['forth_passed'] for row in replay['roles']], [None, None])
        self.assertEqual([row['predicate_diagnostic']['status'] for row in replay['roles']],
                         ['passed', 'passed'])
        self.assertTrue(all(row['predicate_diagnostic']['scope'] ==
                            'separate diagnostic spend; not the joint transaction' for row in replay['roles']))
        tx, parents = self.assert_fresh_script_inputs(replay, [5, 4])
        validate_at_heights(tx, parents, spend_height=4, activation_height=2, utxo_heights=(3, 3))

    def test_changed_forth_rule_changes_the_computed_candidate_and_script(self):
        b4 = MODEL.parent / 'b4.json'
        b4_id = 'fad242c8a287758b4bd9f019868e14071ced4bb34ee74f2d5b1407da0c0f07af'
        code, baseline = self.invoke()
        self.assertEqual(code, 0, baseline)
        code, changed = self.invoke_model(b4, b4_id)
        self.assertEqual(code, 0, changed)
        self.assertEqual(changed['status'], 'chain_passed')
        self.assertEqual(changed['solver']['certificate']['claim']['point'], [2, 7])
        self.assertEqual(changed['solver']['verification']['completeness_check']['classification'], 'unique')
        self.assertEqual([i['witness'] for i in changed['candidate']['inputs']], [[2, 7], [2, 7]])
        self.assertEqual(changed['candidate']['outputs'][0]['state'], [2, 7])
        self.assertEqual(changed['transaction_replay']['chain_gang_script_status'], 'passed')
        self.assert_fresh_script_inputs(changed['transaction_replay'], [2, 7])
        original_rules = baseline['source_compilation']['predicates']
        changed_rules = changed['source_compilation']['predicates']
        self.assertEqual(original_rules[0]['predicate_script_sha256'], changed_rules[0]['predicate_script_sha256'])
        self.assertNotEqual(original_rules[1]['source_sha256'], changed_rules[1]['source_sha256'])
        self.assertNotEqual(original_rules[1]['predicate_script_sha256'], changed_rules[1]['predicate_script_sha256'])

    def test_bad_witness_and_wrong_output_have_fresh_transaction_preimages(self):
        baseline_code, baseline = self.invoke()
        self.assertEqual(baseline_code, 0, baseline)
        baseline_parents = baseline['transaction_replay']['parent_transactions']
        code, report = self.invoke('--diagnostic-witness', 4, 5)
        self.assertEqual(code, 1, report)
        self.assertEqual(report['status'], 'chain_rejected')
        self.assertEqual(report['solver']['certificate']['claim']['point'], [5, 4])
        replay = report['transaction_replay']
        self.assertEqual(replay['parent_transactions'], baseline_parents)
        self.assertEqual(replay['chain_gang_script_status'], 'rejected')
        self.assertEqual([r['forth_passed'] for r in replay['roles']], [None, None])
        self.assertEqual([r['predicate_diagnostic']['status'] for r in replay['roles']], ['passed', 'rejected'])
        self.assertEqual(report['candidate']['outputs'][0]['state'], [4, 5])
        self.assert_fresh_script_inputs(replay, [4, 5])

        code, report = self.invoke('--diagnostic-output-state', 4, 5)
        self.assertEqual(code, 1, report)
        self.assertEqual(report['status'], 'chain_rejected')
        replay = report['transaction_replay']
        self.assertEqual(replay['parent_transactions'], baseline_parents)
        self.assertEqual(replay['chain_gang_script_status'], 'rejected')
        self.assertEqual([r['predicate_diagnostic']['status'] for r in replay['roles']], ['passed', 'passed'])
        self.assertEqual(report['candidate']['outputs'][0]['state'], [4, 5])
        self.assertIn('exact sole output lock and amount', replay['coverage']['bindings'])
        self.assert_fresh_script_inputs(replay, [5, 4], [4, 5])

    def test_designated_parent_never_silently_downgrades(self):
        code, report = self.invoke('--parent-policy', 'anchored', '--expected-parent', '11' * 32)
        self.assertNotEqual(code, 0, report)
        self.assertEqual(report['status'], 'compile_rejected')
        replay = report['transaction_replay']
        self.assertEqual(replay['parent_policy'], 'anchored')
        self.assertFalse(replay['expected_parent']['trusted'])
        self.assertEqual(replay['candidate'], 'not_read')
        self.assertEqual({item['code'] for item in replay['diagnostics']},
                         {'designated_parent_not_enforced', 'trusted_anchor_not_established'})

    def test_fraction_is_not_coerced_to_an_integer_transaction(self):
        b3 = MODEL.parent / 'b3.json'
        b3_id = '3799f4835e60d8a90b4b4a4ae82d90f00c98dc868682519c0d00439241ce11ca'
        code, report = self.invoke_model(b3, b3_id)
        self.assertEqual(code, 2, report)
        self.assertEqual(report['status'], 'unsupported')
        self.assertEqual(report['solver']['status'], 'solution_verified')
        self.assertEqual(report['solver']['certificate']['claim']['point'], [5, 13])
        self.assertEqual(report['solver']['certificate']['claim']['denominator'], 2)
        self.assertIsNone(report['transaction_replay'])

        code, report = self.invoke_model(MODEL, b3_id)
        self.assertEqual(code, 2, report)
        self.assertEqual(report['status'], 'error')
        self.assertIn('independently expected model digest', report['reason'])
        self.assertNotIn('transaction_replay', report)


if __name__ == '__main__':
    unittest.main()
