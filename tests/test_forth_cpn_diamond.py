"""Real offline Script checks for the narrow Forth assertion diamond.

The synthetic transactions below are not broadcast. In particular, separate
successful script executions are not a proof that a Next join is authorized.
"""
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fourthgraph.workflow.cpn_diamond import compile_forth_diamond
from fourthgraph.workflow.forth_cpn import load_forth_graph
from fourthgraph.workflow.path_verify import PathError
from tests.test_cpn_assertion_binding import has_chain_gang, replay
from tests.test_forth_typed_cpn import no_json

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'projects/workflow-examples/joint-complex-quadratic'


def script(artifact):
    code = bytes.fromhex(artifact['script_hex'])
    assert len(code) == artifact['bytes']
    assert sha256(code).hexdigest() == artifact['sha256']
    return code


class ForthDiamondTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix='4thgraph-diamond-test-')
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name) / 'example'
        shutil.copytree(EXAMPLE, self.folder)
        self.path = self.folder / 'diamond.fth'
        self.other_binding = self.folder / 'diamond-w.fth'

    def test_forth_constructs_real_typed_diamond(self):
        with no_json():
            graph, sharing, identity = load_forth_graph(self.path)
        self.assertTrue(identity.startswith('forth-cpn-source-sha256/1:'))
        places = {p.name: p for p in graph.places}
        transitions = {t.name: t for t in graph.transitions}
        self.assertEqual(set(transitions), {'a_ab', 'b', 'a_ac', 'c', 'ab', 'ac', 'next'})
        self.assertEqual({p.name for p in graph.places if p.metadata.get('kind') == 'evidence'},
                         {'ev_a_ab', 'ev_b', 'ev_a_ac', 'ev_c', 'ev_ab', 'ev_ac', 'ev_next'})
        for node, inputs, output in (
                ('ab', {'ev_a_ab', 'ev_b'}, 'ev_ab'),
                ('ac', {'ev_a_ac', 'ev_c'}, 'ev_ac'),
                ('next', {'ev_ab', 'ev_ac'}, 'ev_next')):
            transition = transitions[node]
            self.assertEqual(transition.metadata.get('kind'), 'join')
            self.assertEqual(transition.metadata.get('accept'), 'all')
            self.assertEqual({arc.place for arc in transition.inputs}, inputs)
            self.assertEqual([arc.place for arc in transition.outputs], [output])
            self.assertIn(output, places)
        self.assertEqual(len(sharing), 2)
        self.assertEqual(transitions['a_ab'].word, transitions['a_ac'].word)
        self.assertEqual([arc.place for arc in transitions['a_ab'].inputs],
                         [arc.place for arc in transitions['a_ac'].inputs])

    @unittest.skipUnless(has_chain_gang(), 'requires pinned offline chain-gang')
    def test_merged_and_unoptimized_scripts_match_real_engine(self):
        with no_json():
            merged = compile_forth_diamond(self.path, layout='merged', optimize=True)
            plain = compile_forth_diamond(self.path, layout='merged', optimize=False)
            self.assertEqual(merged['status'], 'compiled', merged)
            self.assertEqual(plain['status'], 'compiled', plain)
            self.assertEqual(merged['graph_identity'], plain['graph_identity'])
            compact, original = script(merged['artifact']), script(plain['artifact'])
            self.assertLess(len(compact), len(original))
            compact_segments = [s for s in merged['artifact']['segments'] if s['kind'] == 'predicate']
            original_segments = [s for s in plain['artifact']['segments'] if s['kind'] == 'predicate']
            self.assertEqual(len(compact_segments), 3)
            self.assertEqual(len(original_segments), 4)
            self.assertEqual((len(compact), len(original)), (57, 64))
            nodes = {n['transition']: n for n in merged['nodes']}
            self.assertEqual(nodes['a_ab']['representative'], nodes['a_ac']['representative'])
            self.assertEqual(nodes['a_ab']['artifact_references'], nodes['a_ac']['artifact_references'])
            self.assertEqual(nodes['a_ab']['inputs'], nodes['a_ac']['inputs'])
            self.assertEqual(nodes['a_ab']['source_sha256'], nodes['a_ac']['source_sha256'])
            self.assertEqual(nodes['a_ab']['boundary'], nodes['a_ac']['boundary'])
            graph, _, _ = load_forth_graph(self.path)
            graph_edges = {(t.name, side, arc.name, arc.place)
                           for t in graph.transitions
                           for side, arcs in (('input', t.inputs), ('output', t.outputs))
                           for arc in arcs}
            self.assertEqual({(e['transition'], e['direction'], e['port'], e['place'])
                              for e in merged['edges']}, graph_edges)
            for edge in merged['edges']:
                if edge['transition'] in nodes and edge['direction'] == 'input':
                    self.assertEqual(edge['mode'], 'read')
                    self.assertIsNotNone(edge['artifact_references'])
                    ref = edge['artifact_references']
                    span = ref['predicate']
                    emitted = compact[span['start']:span['end_exclusive']]
                    node = nodes[edge['transition']]
                    self.assertEqual(sha256(emitted).hexdigest(), node['predicate_sha256'])
                    arg_index = next(i for i, arg in enumerate(node['inputs'])
                                     if arg['port'] == edge['port'] and arg['place'] == edge['place'])
                    self.assertEqual(ref['stack_depth_from_top'], 1 - arg_index)
                if edge['transition'] == 'next' and edge['direction'] == 'input':
                    self.assertEqual(edge['mode'], 'consume')
                    self.assertIsNone(edge['artifact_references'])
            plain_nodes = {n['transition']: n for n in plain['nodes']}
            self.assertNotEqual(plain_nodes['a_ab']['representative'], plain_nodes['a_ac']['representative'])
            for values, accepted in [([0, 1], True), ([0, -1], False),
                                     ([1, 1], False), ([0, 0], False), ([1, -1], False)]:
                with self.subTest(values=values):
                    self.assertEqual(replay(compact, values), accepted)
                    self.assertEqual(replay(original, values), accepted)

    @unittest.skipUnless(has_chain_gang(), 'requires pinned offline chain-gang')
    def test_split_executes_both_parts_but_cannot_prove_next(self):
        with no_json():
            split = compile_forth_diamond(self.path, layout='split')
            self.assertEqual(split['status'], 'unsupported')
            self.assertIsNone(split['artifact'])
            self.assertIn('split_binding_unsupported', {d['code'] for d in split['diagnostics']})
            parts = {p['root']: p for p in split['parts']}
            self.assertEqual(set(parts), {'ev_ab', 'ev_ac'})
            self.assertTrue(all(p['status'] == 'compiled' for p in parts.values()))
            ab, ac = script(parts['ev_ab']['artifact']), script(parts['ev_ac']['artifact'])
            self.assertEqual((len(ab), len(ac)), (40, 44))
            self.assertNotEqual(parts['ev_ab']['boundary'], parts['ev_ac']['boundary'])
            for values, ab_expected, ac_expected in [([0, 1], True, True),
                                                     ([0, -1], False, True),
                                                     ([1, 1], False, False),
                                                     ([0, 0], False, False)]:
                with self.subTest(values=values):
                    self.assertEqual(replay(ab, values), ab_expected)
                    self.assertEqual(replay(ac, values), ac_expected)
            # Distinct witnesses can both pass their respective scripts. This
            # is precisely why independent success cannot authenticate Next.
            self.assertTrue(replay(ab, [0, 1]))
            self.assertTrue(replay(ac, [0, -1]))
            submitted = compile_forth_diamond(self.path, layout='split',
                                             evidence={'ab': parts['ev_ab'], 'ac': parts['ev_ac']})
            self.assertEqual(submitted['status'], 'unsupported')
            self.assertIsNone(submitted['artifact'])
            self.assertIn('external_evidence_unsupported', {d['code'] for d in submitted['diagnostics']})

    @unittest.skipUnless(has_chain_gang(), 'requires pinned offline chain-gang')
    def test_different_place_binding_never_reuses_or_authenticates_result(self):
        with no_json():
            different = compile_forth_diamond(self.other_binding, layout='merged')
            self.assertEqual(different['status'], 'unsupported')
            self.assertIsNone(different['artifact'])
            nodes = {node['transition']: node for node in different['nodes']}
            self.assertNotEqual(nodes['a_ab']['representative'], nodes['a_ac']['representative'])
            self.assertEqual([arg['place'] for arg in nodes['a_ab']['inputs']], ['z_re', 'z_im'])
            self.assertEqual([arg['place'] for arg in nodes['a_ac']['inputs']], ['w_re', 'w_im'])
            split = compile_forth_diamond(self.other_binding, layout='split')
            self.assertEqual(split['status'], 'unsupported')
            self.assertIsNone(split['artifact'])
            parts = {p['root']: p for p in split['parts']}
            ab, ac = script(parts['ev_ab']['artifact']), script(parts['ev_ac']['artifact'])
            self.assertTrue(replay(ab, [0, 1]))
            self.assertTrue(replay(ac, [0, -1]))
            self.assertFalse(replay(ac, [1, 1]))
            rejected = compile_forth_diamond(self.other_binding, layout='split',
                                            evidence={'input_bindings': {'z': [0, 1], 'w': [0, -1]}})
            self.assertEqual(rejected['status'], 'unsupported')
            self.assertIsNone(rejected['artifact'])

    @unittest.skipUnless(has_chain_gang(), 'requires pinned offline chain-gang')
    def test_other_problem_result_is_not_accepted_as_external_evidence(self):
        with no_json():
            original = compile_forth_diamond(self.path, layout='split')
            old_identity = original['graph_identity']
            formulas = self.folder / 'diamond-formulas.fth'
            previous = formulas.read_text()
            changed = previous.replace('im 1 int- ;', 'im 1 int+ ;', 1)
            self.assertNotEqual(previous, changed)
            formulas.write_text(changed, encoding='utf-8')
            other = compile_forth_diamond(self.path, layout='split')
            self.assertNotEqual(old_identity, other['graph_identity'])
            self.assertTrue(replay(script(original['parts'][0]['artifact']), [0, 1]))
            self.assertFalse(replay(script(other['parts'][0]['artifact']), [0, 1]))
            self.assertTrue(replay(script(other['parts'][0]['artifact']), [0, -1]))
            rejected = compile_forth_diamond(self.path, layout='split', evidence={
                'previous_problem': old_identity, 'part': original['parts'][0]})
            self.assertEqual(rejected['status'], 'unsupported')
            self.assertIsNone(rejected['artifact'])
            self.assertIn('external_evidence_unsupported', {d['code'] for d in rejected['diagnostics']})

    @unittest.skipUnless(has_chain_gang(), 'requires pinned offline chain-gang')
    def test_same_predicate_bytes_under_other_word_are_not_reused(self):
        source = self.path.read_text()
        source = source.replace(': word-b ', ': word-alt ( -- bytes ) bytes-hex 6161 ;\n: word-b ', 1)
        source = source.replace('node-a-ac word-a party', 'node-a-ac word-alt party', 1)
        self.path.write_text(source, encoding='utf-8')
        formulas = self.folder / 'diamond-formulas.fth'
        formulas.write_text(formulas.read_text() + '\nformula: aa ( component component -- residual ) {: re im :} re ;\n',
                            encoding='utf-8')
        with no_json():
            report = compile_forth_diamond(self.path, layout='merged')
            self.assertEqual(report['status'], 'compiled', report)
            nodes = {n['transition']: n for n in report['nodes']}
            self.assertEqual(nodes['a_ab']['predicate_sha256'], nodes['a_ac']['predicate_sha256'])
            self.assertNotEqual(nodes['a_ab']['formula'], nodes['a_ac']['formula'])
            self.assertNotEqual(nodes['a_ab']['representative'], nodes['a_ac']['representative'])
            predicates = [s for s in report['artifact']['segments'] if s['kind'] == 'predicate']
            self.assertEqual(len(predicates), 4)
            self.assertTrue(replay(script(report['artifact']), [0, 1]))
            self.assertFalse(replay(script(report['artifact']), [1, 1]))

    @unittest.skipUnless(has_chain_gang(), 'requires pinned offline chain-gang')
    def test_equal_result_does_not_make_different_rule_the_same(self):
        source = self.path.read_text().replace('node-a-ac word-a party', 'node-a-ac word-b party', 1)
        self.path.write_text(source, encoding='utf-8')
        with no_json():
            report = compile_forth_diamond(self.path)
            self.assertEqual(report['status'], 'compiled', report)
            nodes = {n['transition']: n for n in report['nodes']}
            self.assertNotEqual(nodes['a_ab']['formula'], nodes['a_ac']['formula'])
            self.assertNotEqual(nodes['a_ab']['representative'], nodes['a_ac']['representative'])
            # At z=(0,1), both A and B return zero; sharing on the basis of
            # that value would be unsound for other inputs.
            self.assertTrue(replay(script(report['artifact']), [0, 1]))
            self.assertFalse(replay(script(report['artifact']), [0, -1]))

    def test_equal_code_but_distinct_source_or_party_is_not_reused(self):
        original = self.path.read_text()
        (self.folder / 'other.fth').write_bytes((self.folder / 'diamond-formulas.fth').read_bytes())
        alternatives = [
            original.replace(': source ', ': other-source ( -- bytes ) bytes-hex 6f746865722e667468 ;\n: source ', 1)
                    .replace('node-a-ac word-a party source', 'node-a-ac word-a party other-source', 1),
            original.replace(': party ', ': other-party ( -- bytes ) bytes-hex 42 ;\n: party ', 1)
                    .replace('node-a-ac word-a party source', 'node-a-ac word-a other-party source', 1),
        ]
        for changed in alternatives:
            self.assertNotEqual(changed, original)
            self.path.write_text(changed, encoding='utf-8')
            with self.subTest(change=alternatives.index(changed)), no_json():
                report = compile_forth_diamond(self.path)
                self.assertEqual(report['status'], 'compiled', report)
                nodes = {n['transition']: n for n in report['nodes']}
                self.assertEqual(nodes['a_ab']['predicate_sha256'], nodes['a_ac']['predicate_sha256'])
                self.assertNotEqual(nodes['a_ab']['representative'], nodes['a_ac']['representative'])
                self.assertEqual(len([s for s in report['artifact']['segments'] if s['kind'] == 'predicate']), 4)

    def test_swapped_input_bindings_never_reuse(self):
        original = self.path.read_text()
        old = ('node-a-ac word-a party source transition\n'
               '    port-re z-re arc  port-im z-im arc')
        new = ('node-a-ac word-a party source transition\n'
               '    port-re z-im arc  port-im z-re arc')
        self.assertIn(old, original)
        self.path.write_text(original.replace(old, new, 1), encoding='utf-8')
        with no_json():
            report = compile_forth_diamond(self.path)
            nodes = {n['transition']: n for n in report['nodes']}
            self.assertNotEqual(nodes['a_ab']['representative'], nodes['a_ac']['representative'])
            self.assertEqual([i['place'] for i in nodes['a_ac']['inputs']], ['z_im', 'z_re'])
            self.assertEqual(report['status'], 'unsupported')
            self.assertIsNone(report['artifact'])

    def test_rejects_damaged_graph_instead_of_optimizing_it_away(self):
        source = self.path.read_text()
        damaged = source.replace('port-out ev-a-ac out-arc', 'port-out ev-a-ab out-arc', 1)
        self.assertNotEqual(source, damaged)
        self.path.write_text(damaged, encoding='utf-8')
        with no_json(), self.assertRaisesRegex(PathError, 'multiple producers'):
            compile_forth_diamond(self.path, layout='merged')

    def test_formal_cli_writes_expected_local_artifacts(self):
        merged_dir, plain_dir, split_dir = (self.folder / name for name in ('merged', 'plain', 'split'))
        base = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn',
                'compile-forth-diamond', str(self.path)]
        outcomes = []
        for extra in (['--layout', 'merged', '--output-dir', str(merged_dir)],
                      ['--layout', 'merged', '--no-optimize', '--output-dir', str(plain_dir)],
                      ['--layout', 'split', '--output-dir', str(split_dir)]):
            outcomes.append(subprocess.run(base + extra, cwd=ROOT, capture_output=True, text=True, timeout=30))
        self.assertEqual([r.returncode for r in outcomes], [0, 0, 2],
                         [(r.stdout, r.stderr) for r in outcomes])
        self.assertIn('status: unsupported', outcomes[2].stdout)
        self.assertIn('split_binding_unsupported', outcomes[2].stdout)
        actual = [merged_dir / 'merged.script', plain_dir / 'merged.script']
        self.assertEqual([len(path.read_bytes()) for path in actual], [57, 64])
        merged = compile_forth_diamond(self.path)
        self.assertEqual(actual[0].read_bytes(), script(merged['artifact']))
        # Split is unsupported for cross-transaction binding; do not publish
        # partial diagnostic scripts under a delivery output directory.
        self.assertFalse(split_dir.exists())


    def test_cli_does_not_overwrite_existing_script(self):
        directory = self.folder / 'occupied-output'
        directory.mkdir()
        destination = directory / 'merged.script'
        destination.write_bytes(b'keep existing')
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn',
                   'compile-forth-diamond', str(self.path), '--layout', 'merged',
                   '--output-dir', str(directory)]
        run = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(run.returncode, 0, (run.stdout, run.stderr))
        self.assertNotIn('status: compiled', run.stdout)
        self.assertEqual(destination.read_bytes(), b'keep existing')
        self.assertEqual({entry.name for entry in directory.iterdir()}, {'merged.script'})


    def test_split_collision_never_publishes_a_partial_result(self):
        directory = self.folder / 'split-occupied'
        directory.mkdir()
        sentinel = directory / 'part-2.script'
        sentinel.write_bytes(b'owned by caller')
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn',
                   'compile-forth-diamond', str(self.path), '--layout', 'split',
                   '--output-dir', str(directory)]
        run = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(run.returncode, 0, (run.stdout, run.stderr))
        self.assertNotIn('status: compiled', run.stdout)
        self.assertEqual(sentinel.read_bytes(), b'owned by caller')
        self.assertEqual({entry.name for entry in directory.iterdir()}, {'part-2.script'})

    def test_symlink_destination_is_untouched(self):
        real = self.folder / 'symlink-target'
        real.mkdir()
        sentinel = real / 'keep'
        sentinel.write_bytes(b'caller data')
        link = self.folder / 'linked-output'
        link.symlink_to(real, target_is_directory=True)
        from fourthgraph.workflow import forth_diamond_cli
        captured = StringIO()
        with redirect_stdout(captured):
            code = forth_diamond_cli.main([str(self.path), '--output-dir', str(link)])
        self.assertNotEqual(code, 0)
        self.assertNotIn('status: compiled', captured.getvalue())
        self.assertTrue(link.is_symlink())
        self.assertEqual(sentinel.read_bytes(), b'caller data')
        self.assertEqual({entry.name for entry in real.iterdir()}, {'keep'})

    def test_late_destination_collision_is_not_replaced(self):
        from fourthgraph.workflow import forth_diamond_cli
        destination = self.folder / 'late-collision'
        original = forth_diamond_cli._rename_new_directory
        def race(source, target):
            target.mkdir()
            (target / 'foreign').write_bytes(b'external')
            return original(source, target)
        captured = StringIO()
        with patch.object(forth_diamond_cli, '_rename_new_directory', side_effect=race):
            with redirect_stdout(captured):
                code = forth_diamond_cli.main([str(self.path), '--output-dir', str(destination)])
        self.assertNotEqual(code, 0)
        self.assertNotIn('status: compiled', captured.getvalue())
        self.assertEqual((destination / 'foreign').read_bytes(), b'external')
        self.assertEqual({entry.name for entry in destination.iterdir()}, {'foreign'})
        self.assertFalse(list(self.folder.glob('4thgraph-diamond-*')))

    def test_failed_publication_leaves_no_partial_directory(self):
        from fourthgraph.workflow import forth_diamond_cli
        destination = self.folder / 'unpublished'
        captured = StringIO()
        with patch.object(forth_diamond_cli, '_rename_new_directory', side_effect=OSError('injected failure')):
            with redirect_stdout(captured):
                code = forth_diamond_cli.main([str(self.path), '--output-dir', str(destination)])
        self.assertNotEqual(code, 0)
        self.assertNotIn('status: compiled', captured.getvalue())
        self.assertFalse(destination.exists())
        self.assertFalse(list(self.folder.glob('4thgraph-diamond-*')))

    def test_unsupported_platform_fails_closed(self):
        from fourthgraph.workflow import forth_diamond_cli
        destination = self.folder / 'unsupported-platform'
        captured = StringIO()
        from fourthgraph.workflow import atomic_publish
        with patch.object(atomic_publish.sys, 'platform', 'unsupported-test-platform'):
            with redirect_stdout(captured):
                code = forth_diamond_cli.main([str(self.path), '--output-dir', str(destination)])
        self.assertNotEqual(code, 0)
        self.assertIn('unsupported on this platform', captured.getvalue())
        self.assertNotIn('status: compiled', captured.getvalue())
        self.assertFalse(destination.exists())


    def test_compiled_report_missing_artifact_is_not_published(self):
        from fourthgraph.workflow import forth_diamond_cli
        report = compile_forth_diamond(self.path, layout='merged')
        self.assertEqual(report['status'], 'compiled')
        report['artifact'] = None
        destination = self.folder / 'missing-artifact'
        captured = StringIO()
        with patch.object(forth_diamond_cli, 'compile_forth_diamond', return_value=report):
            with redirect_stdout(captured):
                code = forth_diamond_cli.main([str(self.path), '--output-dir', str(destination)])
        self.assertNotEqual(code, 0)
        self.assertNotIn('status: compiled', captured.getvalue())
        self.assertFalse(destination.exists())

    def test_all_artifacts_publish_together_to_new_directory(self):
        from fourthgraph.workflow.forth_diamond_cli import _publish_artifacts
        destination = self.folder / 'published-pair'
        _publish_artifacts(destination, [('part-1.script', b'one'), ('part-2.script', b'two')])
        self.assertEqual((destination / 'part-1.script').read_bytes(), b'one')
        self.assertEqual((destination / 'part-2.script').read_bytes(), b'two')
        self.assertEqual({entry.name for entry in destination.iterdir()},
                         {'part-1.script', 'part-2.script'})


    def test_compiled_report_with_unsupported_part_is_not_published(self):
        from fourthgraph.workflow import forth_diamond_cli
        report = compile_forth_diamond(self.path, layout='split')
        self.assertEqual(len(report['parts']), 2)
        report['status'] = 'compiled'
        report['parts'][1]['status'] = 'unsupported'
        destination = self.folder / 'unsupported-required-part'
        captured = StringIO()
        with patch.object(forth_diamond_cli, 'compile_forth_diamond', return_value=report):
            with redirect_stdout(captured):
                code = forth_diamond_cli.main([str(self.path), '--layout', 'split',
                                                '--output-dir', str(destination)])
        self.assertNotEqual(code, 0)
        self.assertNotIn('status: compiled', captured.getvalue())
        self.assertFalse(destination.exists())


if __name__ == '__main__':
    unittest.main()
