"""Offline raw funding -> source-bound solver -> BSV Script integration."""
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import asm, encode_num, push
from fourthgraph.bsv.transaction import Output, Transaction, preimage_forkid
from fourthgraph.workflow.protocol import BINDING_CODE, FLAG

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / 'projects/workflow-examples/joint-linear'
GFORTH = os.environ.get('GFORTH', 'gforth')
CASES = {
    'two': {'model': '59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b',
            'txid': '4bafa3d7f78a30ff3389cc5839a8c15e808fa6651eb1f439c84c412d83a919cb',
            'point': [5, 4], 'amounts': [10000, 10000]},
    'b4': {'model': 'fad242c8a287758b4bd9f019868e14071ced4bb34ee74f2d5b1407da0c0f07af',
           'txid': 'b7f06fceb638b91f5b8842b6bde52b060f2c571cbddcc83e3229890d681dcb16',
           'point': [2, 7], 'amounts': [11000, 13000]},
}


def dependencies_available():
    try:
        import wasmtime  # noqa: F401
        import tx_engine  # noqa: F401
        return bool(shutil.which(GFORTH)) and chain_metadata()['commit'] == CONTEXT_PIN
    except Exception:
        return False


@unittest.skipUnless(dependencies_available(), 'requires Gforth, Wasmtime and pinned chain-gang')
class RawLinearSpendTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix='4thgraph-raw-spend-')
        self.addCleanup(self.temp.cleanup)
        self.workdir = Path(self.temp.name)

    def invoke(self, name='two', *, funding=None, gforth=GFORTH, a_vout=0, b_vout=1,
               target=None, amount=9000, digest=None, extra=()):
        case = CASES[name]
        target = target if target is not None else case['point']
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn', 'spend-linear-raw',
                   str(EXAMPLES / (name + '.json')), '--funding-raw',
                   str(funding or EXAMPLES / 'funding' / (name + '.raw')),
                   '--a-vout', str(a_vout), '--b-vout', str(b_vout),
                   '--target-state', *map(str, target), '--target-amount', str(amount),
                   '--expected-model-sha256', digest or case['model'], '--gforth', str(gforth), *map(str, extra)]
        proc = subprocess.run(command, cwd=ROOT, env=os.environ.copy(), text=True, capture_output=True, timeout=60)
        self.assertTrue(proc.stdout, proc.stderr)
        return proc.returncode, json.loads(proc.stdout)

    def verify_spend(self, name, report, witness, output_state=None):
        from fourthgraph.bsv.chain_gang import validate_at_heights

        parent_raw = (EXAMPLES / 'funding' / (name + '.raw')).read_bytes()
        parent = Transaction.parse(parent_raw)
        self.assertEqual(parent.serialize(), parent_raw)
        self.assertEqual(parent.txid(), CASES[name]['txid'])
        self.assertEqual([out.value for out in parent.outputs], CASES[name]['amounts'])
        self.assertEqual(report['funding']['txid'], parent.txid())
        self.assertEqual(report['funding']['raw_hex'], parent_raw.hex())
        for index, declared in enumerate(report['funding']['selected_outputs']):
            self.assertEqual(declared['vout'], index)
            self.assertEqual(declared['amount'], parent.outputs[index].value)
            self.assertEqual(declared['script_hex'], parent.outputs[index].script.hex())
        transaction = report['transaction']
        spend = Transaction.parse(bytes.fromhex(transaction['raw_hex']))
        self.assertEqual([(entry.txid, entry.vout) for entry in spend.inputs],
                         [(parent.txid_wire(), 0), (parent.txid_wire(), 1)])
        self.assertEqual(transaction['txid'], spend.txid())
        self.assertEqual(len(spend.outputs), 1)
        self.assertEqual(spend.outputs[0].value, 9000)
        target = output_state or witness
        self.assertEqual(spend.outputs[0].script,
                         asm('OP_0 OP_VERIFY') + push(b''.join(n.to_bytes(8, 'little') for n in target)))
        for index, entry in enumerate(spend.inputs):
            preimage = preimage_forkid(spend, index, parent.outputs[index].value, BINDING_CODE, FLAG)
            self.assertEqual(entry.script, b''.join(push(encode_num(n)) for n in witness) + push(preimage))
            record = transaction['inputs'][index]
            self.assertEqual(record['funding_outpoint'], f'{parent.txid()}:{index}')
            self.assertEqual(record['funding_amount'], parent.outputs[index].value)
            self.assertEqual(record['preimage_hex'], preimage.hex())
            self.assertEqual(record['script_sig_hex'], entry.script.hex())
            self.assertNotIn(parent_raw, entry.script)
        return spend, parent, validate_at_heights

    def test_two_frozen_funding_transactions_produce_actual_solved_spends(self):
        raw_two = Transaction.parse((EXAMPLES / 'funding/two.raw').read_bytes())
        raw_b4 = Transaction.parse((EXAMPLES / 'funding/b4.raw').read_bytes())
        self.assertEqual(raw_two.outputs[0].script, raw_b4.outputs[0].script)
        self.assertNotEqual(raw_two.outputs[1].script, raw_b4.outputs[1].script)
        for name, case in CASES.items():
            with self.subTest(name=name):
                code, report = self.invoke(name)
                self.assertEqual(code, 0, report)
                self.assertEqual(report['status'], 'chain_passed')
                self.assertEqual(report['lock_binding']['status'], 'matched')
                rows = report['lock_binding']['rows']
                self.assertEqual([part['integer'] for part in rows[0]['coefficients']], [1, 1])
                self.assertEqual(rows[0]['constant'], -9)
                self.assertEqual([part['integer'] for part in rows[1]['coefficients']],
                                 [2 if name == 'two' else 4, 1])
                self.assertEqual(rows[1]['constant'], -14 if name == 'two' else -15)
                self.assertEqual(report['transaction']['chain_gang']['commit'], CONTEXT_PIN)
                self.assertEqual(report['solver']['solver']['backend'], 'gforth')
                self.assertEqual(report['solver']['model_sha256'], case['model'])
                claim = report['solver']['verification']['completeness_check']
                self.assertEqual(claim['classification'], 'unique')
                self.assertEqual(claim['checker']['backend'], 'wasmtime')
                self.assertEqual(claim['claim']['point'], case['point'])
                spend, parent, verify = self.verify_spend(name, report, case['point'])
                verify(spend, (parent,), spend_height=4, activation_height=2, utxo_heights=(3, 3))

    def test_binding_fails_before_solver_for_vout_unknown_lock_and_wrong_rules(self):
        # The non-existent runtime proves these cases fail at the binding
        # stage and never request a Forth solver, not due to the solver failing.
        absent_forth = '/nonexistent/4thgraph-gforth'
        for a, b in ((1, 0), (0, 2), (0, 0)):
            with self.subTest(a_vout=a, b_vout=b):
                code, report = self.invoke(a_vout=a, b_vout=b, gforth=absent_forth)
                self.assertNotEqual(code, 0, report)
                self.assertEqual(report['status'], 'binding_rejected')
                self.assertEqual(report['stage'], 'lock_binding')
                self.assertIsNone(report['solver'])
                self.assertIsNone(report['transaction'])
        parent = Transaction.parse((EXAMPLES / 'funding/two.raw').read_bytes())
        invalid_script = bytearray(parent.outputs[1].script)
        invalid_script[-2] ^= 1
        modified = replace(parent, outputs=(parent.outputs[0], Output(parent.outputs[1].value, bytes(invalid_script))))
        altered = self.workdir / 'unknown-lock.raw'
        altered.write_bytes(modified.serialize())
        code, report = self.invoke(funding=altered, gforth=absent_forth)
        self.assertNotEqual(code, 0, report)
        self.assertEqual(report['status'], 'binding_rejected')
        self.assertEqual(report['stage'], 'lock_binding')
        self.assertIsNone(report['solver'])
        self.assertIsNone(report['transaction'])
        code, report = self.invoke('b4', funding=EXAMPLES / 'funding/two.raw', gforth=absent_forth)
        self.assertNotEqual(code, 0, report)
        self.assertEqual(report['status'], 'binding_rejected')
        self.assertEqual(report['stage'], 'lock_binding')
        self.assertIsNone(report['solver'])
        self.assertIsNone(report['transaction'])

        noncanonical = self.workdir / 'trailing.raw'
        noncanonical.write_bytes(parent.serialize() + b'\0')
        code, report = self.invoke(funding=noncanonical, gforth=absent_forth)
        self.assertNotEqual(code, 0, report)
        self.assertEqual(report['status'], 'binding_rejected')
        self.assertEqual(report['stage'], 'funding_parse')
        self.assertIsNone(report['solver'])

    def test_wrong_witness_has_fresh_preimage_and_script_rejects(self):
        from fourthgraph.bsv.differential import is_chain_gang_script_rejection
        code, report = self.invoke(target=[4, 5], extra=['--diagnostic-witness', 4, 5])
        self.assertEqual(code, 1, report)
        self.assertEqual(report['status'], 'chain_rejected')
        self.assertEqual(report['solver']['certificate']['claim']['point'], [5, 4])
        spend, parent, verify = self.verify_spend('two', report, [4, 5])
        with self.assertRaises(ValueError) as rejected:
            verify(spend, (parent,), spend_height=4, activation_height=2, utxo_heights=(3, 3))
        self.assertTrue(is_chain_gang_script_rejection(rejected.exception), rejected.exception)

    def test_wrong_target_uses_fresh_preimage_and_is_rejected(self):
        from fourthgraph.bsv.differential import is_chain_gang_script_rejection
        code, report = self.invoke(target=[4, 5])
        self.assertEqual(code, 1, report)
        self.assertEqual(report['status'], 'chain_rejected')
        spend, parent, verify = self.verify_spend('two', report, [5, 4], [4, 5])
        with self.assertRaises(ValueError) as rejected:
            verify(spend, (parent,), spend_height=4, activation_height=2, utxo_heights=(3, 3))
        self.assertTrue(is_chain_gang_script_rejection(rejected.exception), rejected.exception)

    def test_anchored_policy_is_not_downgraded(self):
        code, report = self.invoke(extra=['--parent-policy', 'anchored',
                                          '--expected-parent', CASES['two']['txid']])
        self.assertNotEqual(code, 0, report)
        self.assertEqual(report['status'], 'compile_rejected')
        self.assertEqual(report['stage'], 'policy')
        self.assertIsNone(report['solver'])
        self.assertIsNone(report['transaction'])


if __name__ == '__main__':
    unittest.main()
