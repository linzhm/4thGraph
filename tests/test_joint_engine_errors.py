"""Unexpected replay-engine failures must never be called Script rejections."""
from contextlib import redirect_stdout
from io import StringIO
import importlib.util
import json
import os
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.cli import main

ROOT = Path(__file__).resolve().parents[1]
JOINT = ROOT / 'projects/workflow-examples/joint-equations/forth'
CANDIDATE = ROOT / 'projects/workflow-examples/joint-binding/candidates/valid.json'
LINEAR = ROOT / 'projects/workflow-examples/joint-linear'
GFORTH = os.environ.get('GFORTH', 'gforth')


def engine_available():
    try:
        return chain_metadata()['commit'] == CONTEXT_PIN
    except Exception:
        return False


@unittest.skipUnless(engine_available(), 'requires pinned chain-gang')
class EngineErrorTests(unittest.TestCase):
    def invoke_with_engine_error(self, command, error):
        output = StringIO()
        with patch('fourthgraph.bsv.chain_gang.validate_at_heights', side_effect=error), redirect_stdout(output):
            code = main(['cpn', *command])
        report = json.loads(output.getvalue())
        self.assertNotEqual(code, 0)
        self.assertEqual(report['status'], 'error')
        self.assertNotIn('chain_rejected', json.dumps(report))
        self.assertIn('adapter failure', report['reason'])

    def test_joint_fixture_does_not_misclassify_engine_failures(self):
        command = ['check-bound-fixture', str(JOINT / 'a.fth'), str(JOINT / 'b.fth'), str(CANDIDATE)]
        for error in (ValueError('adapter failure'), RuntimeError('adapter failure')):
            with self.subTest(kind=type(error).__name__):
                self.invoke_with_engine_error(command, error)

    @unittest.skipUnless(shutil.which(GFORTH) and importlib.util.find_spec('wasmtime'), 'requires Gforth and Wasmtime')
    def test_linear_replays_do_not_misclassify_engine_failures(self):
        model = json.loads((LINEAR / 'certificates/expected-models.json').read_text())['two']
        common = ['--expected-model-sha256', model, '--gforth', GFORTH]
        commands = [
            ['replay-linear-transaction', str(LINEAR / 'two.json'), *common],
            ['spend-linear-raw', str(LINEAR / 'two.json'), '--funding-raw', str(LINEAR / 'funding/two.raw'),
             '--a-vout', '0', '--b-vout', '1', '--target-state', '5', '4', '--target-amount', '9000', *common],
        ]
        for command in commands:
            for error in (ValueError('adapter failure'), RuntimeError('adapter failure')):
                with self.subTest(command=command[0], kind=type(error).__name__):
                    self.invoke_with_engine_error(command, error)


if __name__ == '__main__':
    unittest.main()
