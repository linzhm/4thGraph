"""Independent safety checks for the offline CPN sibling-binding fixture.

Only internally constructed, unfunded synthetic parents are used.  Captured
transactions and preimages remain in memory; no wire bytes are written out.
"""
from contextlib import redirect_stdout
from io import StringIO
import importlib.util
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import traceback
import unittest
from unittest.mock import patch

from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import preimage_forkid
from fourthgraph.cli import main
from fourthgraph.workflow.protocol import BINDING_CODE, FLAG

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / 'projects/workflow-examples'
SOURCES = EXAMPLES / 'joint-equations/forth'
CANDIDATES = EXAMPLES / 'joint-binding/candidates'
LINEAR = EXAMPLES / 'joint-linear'
MODEL_ID = '59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b'
GFORTH = os.environ.get('GFORTH', 'gforth')


def pinned_engine_available():
    try:
        from tx_engine import Tx  # noqa: F401
        return chain_metadata()['commit'] == CONTEXT_PIN
    except Exception:
        return False


def bound(name='valid'):
    return ['cpn', 'check-bound-fixture', str(SOURCES / 'a.fth'), str(SOURCES / 'b.fth'),
            str(CANDIDATES / (name + '.json'))]


def invoke_in_process(args):
    output = StringIO()
    with redirect_stdout(output):
        code = main(args)
    return code, json.loads(output.getvalue())


def invoke_cli(args):
    env = os.environ.copy()
    env['PYTHONPATH'] = str(ROOT / 'src') + os.pathsep + env.get('PYTHONPATH', '')
    return subprocess.run([sys.executable, '-m', 'fourthgraph.cli', *args], cwd=ROOT, env=env,
                          text=True, capture_output=True, timeout=60)


def assert_redacted(case, report):
    forbidden = {'transaction_hex', 'parent_transactions', 'preimage_hex', 'raw_transaction',
                 'raw_transactions', 'funding_raw', 'locking_script_hex', 'unlocking_script_hex'}
    def visit(value):
        if isinstance(value, dict):
            case.assertFalse(forbidden.intersection(value), value.keys())
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)
    visit(report)


class SyntheticSurfaceTests(unittest.TestCase):
    def test_unsupported_raw_command_and_diagnostic_options_are_rejected(self):
        commands = [
            ['cpn', 'spend-linear-raw', '--help'],
            [*bound(), '--diagnose-omit', 'sibling'],
            ['cpn', 'replay-linear-transaction', str(LINEAR / 'two.json'),
             '--expected-model-sha256', MODEL_ID, '--diagnostic-witness', '4', '5'],
            ['cpn', 'replay-linear-transaction', str(LINEAR / 'two.json'),
             '--expected-model-sha256', MODEL_ID, '--diagnostic-output-state', '4', '5'],
        ]
        for command in commands:
            with self.subTest(command=command):
                run = invoke_cli(command)
                self.assertNotEqual(run.returncode, 0, run.stdout)

    def test_public_check_does_not_accept_injected_compiled_script_or_guard(self):
        from fourthgraph.workflow.joint_binding import check
        for injected in ({'compiled_rules': []}, {'omit_guard': 'sibling'}):
            with self.subTest(injected=injected):
                with self.assertRaises(TypeError):
                    check(SOURCES / 'a.fth', SOURCES / 'b.fth', CANDIDATES / 'valid.json', **injected)

    def test_missing_engine_provenance_is_an_engine_error(self):
        with patch('fourthgraph.workflow.joint_binding.chain_metadata', return_value={'commit': 'wrong'}):
            code, report = invoke_in_process(bound())
        self.assertNotEqual(code, 0)
        self.assertEqual(report['status'], 'engine_error')
        self.assertNotIn('offline_script_rejected', json.dumps(report))
        assert_redacted(self, report)

    def test_anchored_fails_before_reading_nonexistent_candidate(self):
        command = [*bound()[:-1], '/a/nonexistent/synthetic-candidate.json', '--parent-policy', 'anchored']
        run = invoke_cli(command)
        self.assertEqual(run.returncode, 2, run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual(report['status'], 'compile_rejected')
        self.assertEqual(report['candidate'], 'not_read')
        self.assertIn('trusted_anchor_not_established',
                      {item['code'] for item in report['diagnostics']})
        assert_redacted(self, report)


@unittest.skipUnless(pinned_engine_available(), 'requires pinned chain-gang')
class SyntheticEngineSafetyTests(unittest.TestCase):
    def test_real_engine_sees_only_synthetic_inputs_and_fresh_preimages(self):
        from fourthgraph.bsv.chain_gang import validate_at_heights

        # This wraps (rather than mocks out) the independent consensus evaluator.
        observed = []
        def validate_and_observe(tx, parents, **kwargs):
            self.assertEqual(kwargs, {'spend_height': 4, 'activation_height': 2,
                                      'utxo_heights': (3,) * len(tx.inputs)})
            for parent in parents:
                self.assertEqual(len(parent.inputs), 1)
                self.assertIn(parent.inputs[0].txid, (b'\x91' * 32, b'\x92' * 32))
                self.assertEqual(parent.inputs[0].vout, 0)
            by_txid = {parent.txid_wire(): parent for parent in parents}
            wire_secrets = [tx.serialize().hex()] + [parent.serialize().hex() for parent in parents]
            for index, txin in enumerate(tx.inputs):
                self.assertIn(txin.txid, by_txid)
                parent = by_txid[txin.txid]
                preimage = preimage_forkid(tx, index, parent.outputs[txin.vout].value, BINDING_CODE, FLAG)
                self.assertTrue(txin.script.endswith(push(preimage)))
                wire_secrets.append(preimage.hex())
            observed.append(wire_secrets)
            return validate_at_heights(tx, parents, **kwargs)

        for candidate, expected_code, expected_status in (
            ('valid', 0, 'offline_script_passed'),
            ('wrong-state', 1, 'offline_script_rejected'),
            ('wrong-amount', 1, 'offline_script_rejected'),
            ('missing-input', 1, 'offline_script_rejected'),
            ('wrong-position', 1, 'offline_script_rejected'),
        ):
            with self.subTest(candidate=candidate):
                observed.clear()
                with patch('fourthgraph.bsv.chain_gang.validate_at_heights', side_effect=validate_and_observe):
                    code, report = invoke_in_process(bound(candidate))
                self.assertEqual(code, expected_code, report)
                self.assertEqual(report['status'], expected_status)
                self.assertTrue(observed, 'pinned chain-gang was not invoked')
                assert_redacted(self, report)
                result = json.dumps(report)
                for secrets in observed:
                    for secret in secrets:
                        self.assertNotIn(secret, result)

    def test_unexpected_engine_failures_are_not_script_rejections(self):
        for error in (ValueError('adapter failure'), RuntimeError('adapter failure')):
            with self.subTest(error=type(error).__name__):
                with patch('fourthgraph.bsv.chain_gang.validate_at_heights', side_effect=error):
                    code, report = invoke_in_process(bound())
                self.assertNotEqual(code, 0)
                self.assertEqual(report['status'], 'engine_error')
                self.assertEqual(report['reason'], 'chain-gang replay failed')
                self.assertNotIn('adapter failure', json.dumps(report))
                self.assertNotIn('offline_script_rejected', json.dumps(report))
                assert_redacted(self, report)

    def test_direct_api_traceback_hides_engine_exception_text(self):
        from fourthgraph.workflow.joint_binding import check
        from fourthgraph.workflow.path_verify import EngineError
        for error in (ValueError('engine-internal-wire-secret'),
                      RuntimeError('engine-internal-wire-secret')):
            with self.subTest(error=type(error).__name__):
                with patch('fourthgraph.bsv.chain_gang.validate_at_heights', side_effect=error):
                    try:
                        check(SOURCES / 'a.fth', SOURCES / 'b.fth', CANDIDATES / 'valid.json')
                    except EngineError as caught:
                        formatted = ''.join(traceback.format_exception(caught))
                    else:
                        self.fail('engine failure did not raise EngineError')
                self.assertIn('chain-gang replay failed', formatted)
                self.assertNotIn('engine-internal-wire-secret', formatted)

    def test_candidate_cannot_inject_external_funding(self):
        original = json.loads((CANDIDATES / 'valid.json').read_text())
        cases = []
        arbitrary_parent = json.loads(json.dumps(original))
        arbitrary_parent['inputs'][0]['parent'] = 'ab' * 32
        cases.append(arbitrary_parent)
        raw_field = json.loads(json.dumps(original))
        raw_field['funding_raw'] = 'ab' * 200
        cases.append(raw_field)
        with TemporaryDirectory() as directory:
            candidate = Path(directory) / 'candidate.json'
            for document in cases:
                candidate.write_text(json.dumps(document))
                with self.subTest(document=document):
                    code, report = invoke_in_process([*bound()[:-1], str(candidate)])
                    self.assertEqual(code, 2, report)
                    self.assertEqual(report['status'], 'error')
                    assert_redacted(self, report)

    def test_two_of_three_pairs_and_invalid_compositions(self):
        fixture = EXAMPLES / 'joint-binding'
        for name, expected in (('ab', 'offline_script_passed'),
                               ('ac', 'offline_script_passed'),
                               ('bc', 'offline_script_passed'),
                               ('ab-reversed', 'offline_script_rejected'),
                               ('abc', 'offline_script_rejected'),
                               ('ac-foreign', 'offline_script_rejected'),
                               ('bc-different-witness', 'offline_script_rejected')):
            with self.subTest(candidate=name):
                command = [*bound()[:-1], str(fixture / 'two-of-three' / (name + '.json')),
                           '--source-c', str(fixture / 'c.fth')]
                code, report = invoke_in_process(command)
                self.assertEqual(report['status'], expected, report)
                self.assertEqual(code, 0 if expected == 'offline_script_passed' else 1)
                assert_redacted(self, report)

    def test_foreign_pair_is_only_relative_not_an_authenticated_anchor(self):
        code, report = invoke_in_process(bound('foreign-pair'))
        self.assertEqual(code, 0, report)
        self.assertEqual(report['status'], 'offline_script_passed')
        self.assertEqual(report['parent_policy'], 'relative')
        self.assertFalse(report['fixture_reference']['local_match'])
        self.assertFalse(report['fixture_reference']['part_of_relative_policy'])
        self.assertEqual(report['fixture_reference']['on_chain_binding'], 'not_established')
        assert_redacted(self, report)


@unittest.skipUnless(pinned_engine_available() and shutil.which(GFORTH)
                     and importlib.util.find_spec('wasmtime'),
                     'requires Gforth, Wasmtime and pinned chain-gang')
class LinearSyntheticEngineSafetyTests(unittest.TestCase):
    def command(self):
        return ['cpn', 'replay-linear-transaction', str(LINEAR / 'two.json'),
                '--expected-model-sha256', MODEL_ID, '--gforth', GFORTH]

    def test_linear_replay_uses_real_engine_and_redacts_wire_material(self):
        from fourthgraph.bsv.chain_gang import validate_at_heights
        captured = []
        def observe(tx, parents, **kwargs):
            secrets = [tx.serialize().hex()] + [parent.serialize().hex() for parent in parents]
            for parent in parents:
                self.assertEqual(len(parent.inputs), 1)
                self.assertIn(parent.inputs[0].txid, (b'\x91' * 32, b'\x92' * 32))
            parent_by_hash = {parent.txid_wire(): parent for parent in parents}
            for index, txin in enumerate(tx.inputs):
                self.assertIn(txin.txid, parent_by_hash)
                previous = parent_by_hash[txin.txid].outputs[txin.vout]
                preimage = preimage_forkid(tx, index, previous.value, BINDING_CODE, FLAG)
                self.assertTrue(txin.script.endswith(push(preimage)))
                secrets.append(preimage.hex())
            captured.append(secrets)
            return validate_at_heights(tx, parents, **kwargs)
        with patch('fourthgraph.bsv.chain_gang.validate_at_heights', side_effect=observe):
            code, report = invoke_in_process(self.command())
        self.assertEqual(code, 0, report)
        self.assertEqual(report['status'], 'offline_script_passed')
        self.assertTrue(captured)
        assert_redacted(self, report)
        for secrets in captured:
            for secret in secrets:
                self.assertNotIn(secret, json.dumps(report))

    def test_linear_engine_failure_does_not_count_as_script_rejection(self):
        with patch('fourthgraph.bsv.chain_gang.validate_at_heights',
                   side_effect=RuntimeError('adapter failure')):
            code, report = invoke_in_process(self.command())
        self.assertNotEqual(code, 0)
        self.assertEqual(report['status'], 'engine_error')
        self.assertNotIn('adapter failure', json.dumps(report))
        self.assertNotIn('offline_script_rejected', json.dumps(report))
        assert_redacted(self, report)


if __name__ == '__main__':
    unittest.main()
