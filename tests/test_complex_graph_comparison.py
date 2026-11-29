"""Integration checks for the reversible V2 graph comparison experiment."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'projects/workflow-examples/joint-complex-quadratic'
GENERATOR = EXAMPLE / 'graph-experiment.fth'
GFORTH = os.environ.get('GFORTH', 'gforth')


@unittest.skipUnless(shutil.which(GFORTH) and importlib.util.find_spec('wasmtime'),
                     'requires Gforth and Python Wasmtime')
class ComplexGraphComparisonTests(unittest.TestCase):
    def test_actual_comparison_cli(self):
        command = [sys.executable, str(ROOT / 'tools/compare_complex_graph.py'),
                   '--gforth', GFORTH, '--forth-graph', str(GENERATOR)]
        run = subprocess.run(command, cwd=ROOT, env=os.environ.copy(), text=True,
                             capture_output=True, timeout=60)
        self.assertTrue(run.stdout, run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual(run.returncode, 0, report)
        self.assertEqual(report['status'], 'passed')
        checks = report['comparisons']
        for key in ('json_repeat_identical', 'forth_repeat_identical', 'forth_graph_same_normalized_graph',
                    'forth_graph_same_predicate_bytes', 'forth_graph_same_candidate_matrix',
                    'forth_graph_same_certificate_result', 'forth_graph_same_real_certificate_result',
                    'formula_variant_same_raw_graph', 'formula_variant_same_normalized_graph',
                    'formula_variant_only_b_source_changed', 'formula_variant_unchanged_a_predicates',
                    'formula_variant_changed_b_predicates', 'topology_variant_sources_unchanged',
                    'topology_variant_graph_changed', 'topology_variant_a_predicates_unchanged'):
            self.assertTrue(checks[key], key)
        self.assertFalse(checks['forth_graph_same_raw_json'])
        self.assertFalse(checks['forth_graph_same_model_digest'])
        self.assertEqual(checks['original_certificate_on_forth_instance']['reason'], 'certificate_model_mismatch')
        base = report['builds']['json_1']
        self.assertEqual([x['bytes'] for x in base['predicates']], [25, 17, 29, 33])
        self.assertEqual([r['status'] for r in base['candidates']],
                         ['accepted', 'rejected', 'rejected', 'rejected', 'rejected'])
        self.assertEqual(base['certificate']['intersection'], [[0, 1]])
        self.assertEqual(base['real_certificate']['intersection'], [])
        formula = report['builds']['changed_formula']
        self.assertEqual([p['party_pass']['B'] for p in formula['candidates']],
                         [True, False, False, True, False])
        topology = report['builds']['a_only_topology']
        self.assertEqual([r['status'] for r in topology['candidates']],
                         ['accepted', 'accepted', 'rejected', 'rejected', 'rejected'])
        self.assertEqual(topology['certificate']['intersection'], [[0, 1], [0, -1]])
        self.assertEqual(report['scope']['chain_gang'], 'not run; no V2 transaction or consensus claim')

    def test_pinned_input_or_generator_drift_is_rejected_before_building(self):
        from tools import compare_complex_graph as experiment

        with TemporaryDirectory(prefix='4thgraph-graph-drift-') as tmp:
            folder = Path(tmp) / 'example'
            shutil.copytree(EXAMPLE, folder)
            with patch.object(experiment, 'EXAMPLE', folder):
                path = folder / 'two.json'
                path.write_bytes(path.read_bytes() + b' ')
                with self.assertRaisesRegex(RuntimeError, 'pinned V2 source or JSON input differs'):
                    experiment.experiment(GFORTH, GENERATOR)
            generator = Path(tmp) / 'graph.fth'
            generator.write_bytes(GENERATOR.read_bytes() + b'\n\\ modified\n')
            with self.assertRaisesRegex(RuntimeError, 'pinned Forth graph experiment differs'):
                experiment.experiment(GFORTH, generator)


if __name__ == '__main__':
    unittest.main()
