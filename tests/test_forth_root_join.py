"""Offline Script verification of bound, fixed-profile root certificates.

These tests execute actual generated Script against unfunded synthetic
transactions. They do not claim a chain, transaction, or consensus proof.
"""
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.bsv.script import encode_num, push
from fourthgraph.workflow.cpn_diamond import _project, compile_forth_diamond
from fourthgraph.workflow.forth_cpn import load_forth_graph
from fourthgraph.workflow.formula_constraints import compile_assertion_mapping, compile_typed_model
from tests.test_cpn_assertion_binding import has_chain_gang, replay
from tests.test_forth_typed_cpn import no_json


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'projects/workflow-examples/joint-complex-quadratic'


def generated_script(artifact):
    code = bytes.fromhex(artifact['script_hex'])
    if len(code) != artifact['bytes'] or sha256(code).hexdigest() != artifact['sha256']:
        raise AssertionError('Script bytes do not match the compiler artifact')
    return code


def one_leaf(path, leaf_name):
    """Compile the actual Forth graph's selected verifier with its guards."""
    graph, shares, source = load_forth_graph(path)
    leaf = next(t for t in graph.transitions if t.name == leaf_name)
    projected, projected_shares = _project(graph, (leaf,), shares)
    model, _, variables, params, _, checked, _ = compile_typed_model(
        projected, projected_shares, source_id=source, root=path.parent)
    result = compile_assertion_mapping(model, variables, params, target='script',
                                       typed_graph=checked, allow_input_subsets=True)
    if result['status'] != 'compiled':
        raise AssertionError(result)
    return result


def stack(mapping, values):
    return [values[name] for name in mapping['input_place_order']]


@unittest.skipUnless(has_chain_gang(), 'requires pinned offline chain-gang')
class ForthRootJoinTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix='4thgraph-root-join-')
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / 'example'
        shutil.copytree(EXAMPLE, self.folder)

    def source(self, task):
        return self.folder / f'quadratic-roots-g{task}.fth'

    @staticmethod
    def valid(task):
        return {'task': task, 'ki': task, 'kc': task,
                'l1': -2, 'r1': -1, 'l2': 1, 'r2': 2, 'n': 2}

    def test_both_layouts_execute_the_same_valid_and_invalid_matrix(self):
        with no_json():
            for task in (2, 3):
                good = self.valid(task)
                other = 5 - task
                cases = [
                    ('valid', {}, True),
                    ('mixed-isolation', {'ki': other}, False),
                    ('mixed-count', {'kc': other}, False),
                    ('both-evidence-from-other-problem', {'ki': other, 'kc': other}, False),
                    ('other-task-and-evidence', {'task': other, 'ki': other, 'kc': other}, False),
                    ('duplicate-interval', {'l2': -2, 'r2': -1}, False),
                    ('missing-second-interval', {'l2': 0, 'r2': 0}, False),
                    ('wrong-count-one', {'n': 1}, False),
                    ('wrong-count-zero', {'n': 0}, False),
                    ('wrong-count-three', {'n': 3}, False),
                    ('bad-left-endpoint', {'l1': -1}, False),
                    ('bad-right-endpoint', {'r2': 3}, False),
                    ('reversed-first-interval', {'l1': -1, 'r1': -2}, False),
                    ('endpoint-out-of-range', {'r2': 4}, False),
                    ('bad-isolation-polynomial', {'ki': 4}, False),
                    ('bad-count-polynomial', {'kc': 0}, False),
                    ('count-out-of-range', {'n': 5}, False),
                ]
                scripts = []
                for layout in ('merged', 'split-same-script'):
                    report = compile_forth_diamond(self.source(task), layout=layout, allow_input_subsets=True)
                    self.assertEqual(report['status'], 'compiled', report)
                    mapping = report['mapping']
                    self.assertEqual(mapping['input_place_order'], ['task', 'ki', 'kc', 'l1', 'r1', 'l2', 'r2', 'n'])
                    code = generated_script(report['artifact'])
                    scripts.append(code)
                    for label, overrides, expected in cases:
                        with self.subTest(task=task, layout=layout, case=label):
                            self.assertEqual(replay(code, stack(mapping, {**good, **overrides})), expected)
                    with self.subTest(task=task, layout=layout, case='missing-stack-item'):
                        # The pinned engine reports this interpreter failure
                        # separately from an ordinary false/VERIFY result.
                        with self.assertRaisesRegex(ValueError, 'Stack too small'):
                            replay(code, stack(mapping, good)[:-1])
                    # This execution target does not require a clean stack:
                    # earlier stack items are allowed, while all selected
                    # certificate values must still satisfy the same checks.
                    with self.subTest(task=task, layout=layout, case='stack-prefix'):
                        self.assertTrue(replay(code, [1234, -999] + stack(mapping, good)))
                        self.assertFalse(replay(code, [1234, -999] + stack(mapping, {**good, 'n': 1})))
                    raw = b''.join(push(b'\x02\x00') if name == 'n' else push(encode_num(good[name]))
                                   for name in mapping['input_place_order'])
                    with self.subTest(task=task, layout=layout, case='non-canonical-count'):
                        self.assertFalse(replay(code, [], raw_pushes=raw))
                self.assertEqual(scripts[0], scripts[1])

    def test_actual_independent_verifiers_accept_mixed_problem_evidence_but_join_rejects(self):
        with no_json():
            for task in (2, 3):
                other = 5 - task
                isolation = one_leaf(self.source(task), 'b')
                total = one_leaf(self.source(task), 'c')
                iso_code, total_code = generated_script(isolation['artifact']), generated_script(total['artifact'])
                good = self.valid(task)
                mixed = {**good, 'kc': other}
                self.assertTrue(replay(iso_code, stack(isolation, mixed)))
                self.assertTrue(replay(total_code, stack(total, mixed)))
                bad_iso = {**good, 'l2': -2, 'r2': -1}
                self.assertFalse(replay(iso_code, stack(isolation, bad_iso)))
                self.assertFalse(replay(total_code, stack(total, {**good, 'n': 1})))
                # Each verifier enforces its own polynomial profile; it must
                # not rely on the join to reject unsupported coefficients.
                for wrong_k in (0, 1, 4):
                    with self.subTest(task=task, independent_bad_k=wrong_k):
                        self.assertFalse(replay(iso_code, stack(isolation, {**good, 'ki': wrong_k})))
                        self.assertFalse(replay(total_code, stack(total, {**good, 'kc': wrong_k})))
                for layout in ('merged', 'split-same-script'):
                    joined = compile_forth_diamond(self.source(task), layout=layout, allow_input_subsets=True)
                    self.assertFalse(replay(generated_script(joined['artifact']), stack(joined['mapping'], mixed)))

    def test_shared_binding_has_one_actual_script_segment_in_both_layouts(self):
        with no_json():
            for task in (2, 3):
                for layout in ('merged', 'split-same-script'):
                    report = compile_forth_diamond(self.source(task), layout=layout, allow_input_subsets=True)
                    self.assertEqual(report['status'], 'compiled', report)
                    if layout == 'split-same-script':
                        stages = {stage['root']: stage for stage in report['logical_stages']}
                        self.assertEqual(set(stages), {'ev_ab', 'ev_ac'})
                        self.assertEqual({node['transition'] for node in stages['ev_ab']['nodes']}, {'a_ab', 'b'})
                        self.assertEqual({node['transition'] for node in stages['ev_ac']['nodes']}, {'a_ac', 'c'})
                        for stage in stages.values():
                            self.assertEqual(stage['status'], 'compiled')
                            self.assertEqual(stage['boundary'], 'split-same-script')
                            self.assertEqual(stage['artifact_reference'], {
                                'kind': 'same_script', 'sha256': report['artifact']['sha256']})
                    nodes = {node['transition']: node for node in report['nodes']}
                    first, second = nodes['a_ab'], nodes['a_ac']
                    self.assertEqual(first['representative'], second['representative'])
                    self.assertEqual(first['boundary'], second['boundary'])
                    self.assertEqual(first['artifact_references'], second['artifact_references'])
                    predicates = [segment for segment in report['artifact']['segments'] if segment['kind'] == 'predicate']
                    self.assertEqual(len(predicates), 3)
                    self.assertEqual(sum(segment['transition'] == first['representative'] for segment in predicates), 1)
                    script = generated_script(report['artifact'])
                    for node in nodes.values():
                        for ref in node['artifact_references']:
                            section = ref['predicate']
                            self.assertEqual(sha256(script[section['start']:section['end_exclusive']]).hexdigest(),
                                             node['predicate_sha256'])

    def test_multi_input_rejects_unportable_intermediate_even_for_zero_result(self):
        formulas = self.folder / 'quadratic-roots-formulas.fth'
        source = formulas.read_text()
        old = ('    ki task int- let a\n'
               '    kc task int- let b\n'
               '    a a int* b b int* int+ ;')
        replacement = '    task 2000000000 int* task 2000000000 int* int- ;'
        self.assertIn(old, source)
        source = source.replace(old, replacement, 1).replace(
            'range: certificate-residual script-int -1000000 1000001 ;',
            'range: certificate-residual script-int -100000000000 100000000001 ;', 1)
        formulas.write_text(source, encoding='utf-8')
        # At task=2 the mathematical result is zero but each multiplication
        # produces 4,000,000,000, beyond portable ScriptNum arithmetic.
        with no_json():
            for layout in ('merged', 'split-same-script'):
                report = compile_forth_diamond(self.source(2), layout=layout, allow_input_subsets=True)
                self.assertEqual(report['status'], 'unsupported', report)
                self.assertIsNone(report['artifact'])
                self.assertTrue(any('formula intermediate bounds exceed portable ScriptNum range' in item['reason']
                                    for item in report['diagnostics']), report['diagnostics'])

    def test_formal_cli_requires_opt_in_and_writes_one_shared_script(self):
        output = self.folder / 'root-output'
        unsupported_output = self.folder / 'without-opt-in'
        base = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn',
                'compile-forth-diamond', str(self.source(2)), '--layout', 'split-same-script']
        rejected = subprocess.run(base + ['--output-dir', str(unsupported_output)], cwd=ROOT,
                                  capture_output=True, text=True, timeout=30)
        self.assertEqual(rejected.returncode, 2, (rejected.stdout, rejected.stderr))
        self.assertIn('status: unsupported', rejected.stdout)
        self.assertIn('assertion_target_unsupported', rejected.stdout)
        self.assertFalse((unsupported_output / 'merged.script').exists())

        compiled = subprocess.run(base + ['--allow-input-subsets', '--output-dir', str(output)], cwd=ROOT,
                                  capture_output=True, text=True, timeout=30)
        self.assertEqual(compiled.returncode, 0, (compiled.stdout, compiled.stderr))
        self.assertIn('status: compiled', compiled.stdout)
        self.assertIn('input_places: task, ki, kc, l1, r1, l2, r2, n', compiled.stdout)
        code = (output / 'merged.script').read_bytes()
        self.assertEqual(len(code), 445)
        digest = sha256(code).hexdigest()
        self.assertIn(f'script_sha256: {digest}', compiled.stdout)
        self.assertIn(f'stage: ab root=ev_ab boundary=split-same-script nodes=a_ab,b same_script_sha256={digest}',
                      compiled.stdout)
        self.assertIn(f'stage: ac root=ev_ac boundary=split-same-script nodes=a_ac,c same_script_sha256={digest}',
                      compiled.stdout)
        self.assertTrue(replay(code, [2, 2, 2, -2, -1, 1, 2, 2]))


if __name__ == '__main__':
    unittest.main()
