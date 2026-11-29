"""Exercise both canonical planner and Forth consumers through explicit argv."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.workflow.protocol import main

ROOT = Path(__file__).resolve().parents[1]


class CrossBranchCPNDispatchTests(unittest.TestCase):
    def test_planner_and_bivariate_consumer_share_explicit_argv_entry(self):
        graph = {
            'schema_version': 1,
            'places': [
                {'name': 'before', 'type': 'cell', 'initial': 1},
                {'name': 'after', 'type': 'cell'},
            ],
            'transitions': [{
                'name': 'step',
                'inputs': [{'name': 'in', 'place': 'before', 'type': 'cell'}],
                'outputs': [{'name': 'out', 'place': 'after', 'type': 'cell'}],
            }],
        }
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'graph.json'
            path.write_text(json.dumps(graph), encoding='utf-8')
            output = StringIO()
            with redirect_stdout(output):
                main(['cpn', 'check-model', str(path)])
            planner = json.loads(output.getvalue())
        self.assertTrue(planner['ok'])
        self.assertTrue(planner['analysis']['complete'])
        self.assertEqual(len(planner['analysis']['states']), 2)

        source = ROOT / 'projects/workflow-examples/joint-equations/bivariate-quadratic.fth'
        output = StringIO()
        with redirect_stdout(output):
            status = main(['cpn', 'solve-forth-bivariate', str(source),
                           '1', '0', '1', '-25', '0', '1', '0', '-12', '--domain', 'real'])
        algebra = json.loads(output.getvalue())
        self.assertEqual(status, 0)
        self.assertEqual(algebra['status'], 'verified')
        self.assertTrue(algebra['verification']['complete'])
        self.assertEqual(algebra['verification']['points_checked'], 4)


if __name__ == '__main__':
    unittest.main()
