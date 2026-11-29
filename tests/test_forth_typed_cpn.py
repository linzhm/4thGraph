"""Direct Forth CPN compilation stays native, with unchanged Script semantics."""
import builtins
from contextlib import ExitStack, contextmanager, redirect_stdout
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from io import StringIO
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fourthgraph.compiler.source import CompileError
from fourthgraph.workflow import forth_cpn
from fourthgraph.workflow.forth_cpn_compile import compile_forth_cpn, main as compile_forth_main
from fourthgraph.workflow.formula_constraints import (
    _digest, check_typed_model, compile_assertion_mapping, compile_model,
    compile_typed_model, typed_model_digest,
)
from fourthgraph.workflow.logical_cpn import Arc, CPNError, LogicalCPN, Place, Transition, parse_net
from fourthgraph.workflow.path_verify import PathError
from tests.test_cpn_assertion_binding import has_chain_gang, replay

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'projects/workflow-examples/joint-complex-quadratic'
FORTH = EXAMPLE / 'graph-direct.fth'
CHAIN_AVAILABLE = has_chain_gang()


@contextmanager
def no_json():
    """Reject codec calls and JSON file reads for the entire native pipeline."""
    path_open, builtin_open = Path.open, builtins.open
    def guard_path(path, *args, **kwargs):
        if path.suffix.lower() == '.json':
            raise AssertionError('JSON path access in native pipeline')
        return path_open(path, *args, **kwargs)
    def guard_builtin(path, *args, **kwargs):
        if isinstance(path, (str, bytes, Path)) and str(path).lower().endswith('.json'):
            raise AssertionError('JSON file access in native pipeline')
        return builtin_open(path, *args, **kwargs)
    with ExitStack() as stack:
        for operation in ('load', 'loads', 'dump', 'dumps'):
            stack.enter_context(patch.object(json, operation, side_effect=AssertionError('JSON codec in native pipeline')))
        stack.enter_context(patch.object(Path, 'open', guard_path))
        stack.enter_context(patch.object(builtins, 'open', guard_builtin))
        yield


def compile_direct(path=FORTH):
    graph, sharing, source_id = forth_cpn.load_forth_graph(path)
    compiled = compile_typed_model(graph, sharing, source_id=source_id, root=path.parent)
    model, _, variables, params, _, validated, _ = compiled
    mapping = compile_assertion_mapping(model, variables, params, target='script', typed_graph=validated)
    return graph, sharing, source_id, compiled, mapping


def detached_source(source):
    source = source.replace(': port-re ', ': b-re ( -- bytes ) bytes-hex 625f7265 ;\n: b-im ( -- bytes ) bytes-hex 625f696d ;\n: port-re ', 1)
    source = source.replace('    z-im -10 10 cpn-place', '    z-im -10 10 cpn-place\n    b-re -10 10 cpn-place\n    b-im -10 10 cpn-place', 1)
    for node, word in (('b-real-node', 'b-real-word'), ('b-imag-node', 'b-imag-word')):
        old = f'{node} {word} party-b b-source transition\n    port-re z-re arc  port-im z-im arc'
        assert old in source
        source = source.replace(old, f'{node} {word} party-b b-source transition\n    port-re b-re arc  port-im b-im arc', 1)
    source = source.replace('    port-im z-im sharing ;', '    port-im z-im sharing\n    port-re b-re sharing\n    port-im b-im sharing ;', 1)
    return source


class DirectForthCPNTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix='4thgraph-direct-cpn-')
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / 'example'
        shutil.copytree(EXAMPLE, self.folder)
        self.forth = self.folder / 'graph-direct.fth'

    def test_formal_entry_and_cli_without_json(self):
        output = self.folder / 'output.script'
        stdout = StringIO()
        with no_json(), redirect_stdout(stdout):
            compiled, mapping = compile_forth_cpn(self.forth)
            self.assertEqual(compiled[-1], mapping['source_model_sha256'])
            self.assertEqual(compile_forth_main([str(self.forth), '--target', 'script', '--output', str(output)]), 0)
            self.assertEqual(output.read_bytes(), bytes.fromhex(mapping['artifact']['script_hex']))
            self.assertEqual(compile_forth_main([str(self.forth), '--target', 'chain']), 2)
        self.assertIn('script_bytes: 132', stdout.getvalue())
        self.assertIn('status: unsupported', stdout.getvalue())

    def test_compile_does_not_overwrite_existing_output(self):
        output = self.folder / 'existing.script'
        output.write_bytes(b'SENTINEL')
        with redirect_stdout(StringIO()) as report:
            status = compile_forth_main([str(self.forth), '--target', 'script', '--output', str(output)])
        self.assertEqual(status, 2)
        self.assertEqual(output.read_bytes(), b'SENTINEL')
        self.assertIn('File exists', report.getvalue())
        self.assertNotIn('status: compiled', report.getvalue())

    def test_subset_script_cli_is_opt_in_and_emits_the_shared_place_artifact(self):
        source = ROOT / 'projects/workflow-examples/joint-equations/bivariate-quadratic.fth'
        output = self.folder / 'bivariate.script'
        default = StringIO()
        with redirect_stdout(default):
            self.assertEqual(compile_forth_main([str(source), '--target', 'script', '--output', str(output)]), 2)
        self.assertIn('status: unsupported', default.getvalue())
        self.assertFalse(output.exists())
        explicit = StringIO()
        with redirect_stdout(explicit):
            self.assertEqual(compile_forth_main([str(source), '--target', 'script', '--allow-input-subsets',
                                             '--output', str(output)]), 0)
        self.assertIn('status: compiled', explicit.getvalue())
        self.assertIn('input_place_order: x y p1 q1 r1 c1 p2 q2 r2 c2', explicit.getvalue())
        self.assertIn('scope: top 10 stack values in input-place order', explicit.getvalue())
        compiled, mapping = compile_forth_cpn(source, target='script', allow_input_subsets=True)
        self.assertEqual(output.read_bytes(), bytes.fromhex(mapping['artifact']['script_hex']))
        self.assertEqual(len(compiled[2]), 10)

    def test_native_pipeline_never_uses_json_and_reproduces_legacy_script(self):
        old, _, variables, params, _ = compile_model(self.folder / 'two.json')
        old_graph = parse_net(old['graph'])
        old_mapping = compile_assertion_mapping(old, variables, params, target='script')
        self.assertEqual(_digest(old), 'a55f4bc9ef82105662064055eababae9e3be5176a5c63620ff78f4993dff5b58')
        with no_json(), patch.object(forth_cpn, 'evaluate', wraps=forth_cpn.evaluate) as evaluated:
            graph, sharing, source_id, compiled, mapping = compile_direct(self.forth)
            model, _, _, _, warnings, validated, model_id = compiled
            self.assertIsInstance(graph, LogicalCPN)
            self.assertTrue(all(isinstance(place, Place) for place in graph.places))
            self.assertTrue(all(isinstance(transition, Transition) for transition in graph.transitions))
            self.assertTrue(all(isinstance(arc, Arc) for t in graph.transitions for arc in t.inputs))
            self.assertEqual(graph, old_graph)
            self.assertEqual(validated, old_graph)
            self.assertEqual(model['graph'], old['graph'])
            self.assertEqual(model['must_share'], old['must_share'])
            self.assertEqual(warnings, [])
            self.assertTrue(source_id.startswith('forth-cpn-source-sha256/1:'))
            self.assertEqual(model_id, typed_model_digest(model))
            self.assertEqual(mapping['source_model_sha256'], model_id)
            self.assertEqual(mapping['edges'], old_mapping['edges'])
            self.assertEqual(mapping['shared_values'], old_mapping['shared_values'])
            self.assertEqual(mapping['artifact'], old_mapping['artifact'])
            script = bytes.fromhex(mapping['artifact']['script_hex'])
            self.assertEqual(len(script), 132)
            self.assertEqual(sha256(script).hexdigest(), '611b1bcc17ae7e7ba9368784a4e7063f177727ad30366266dc355ffed32ee26f')
            self.assertEqual(check_typed_model(compiled, {'z_re': 0, 'z_im': 1})[1], 0)
            self.assertEqual(check_typed_model(compiled, {'z_re': 0, 'z_im': -1})[1], 1)
            self.assertEqual(check_typed_model(compiled, {'z_re': 1, 'z_im': 0})[1], 1)
            with self.assertRaises(PathError):
                check_typed_model(compiled, {'z_re': 0, 'z_im': -1, 'b_re': 1, 'b_im': 0})
            self.assertEqual(evaluated.call_count, 1)
        self.assertNotEqual(model_id, _digest(old))

    @unittest.skipUnless(CHAIN_AVAILABLE, 'requires pinned offline chain-gang')
    def test_offline_chain_engine_shared_values_under_json_ban(self):
        # The real independent Script engine receives the actual native artifact.
        with no_json():
            _, _, _, _, mapping = compile_direct(self.forth)
            script = bytes.fromhex(mapping['artifact']['script_hex'])
            self.assertTrue(replay(script, [0, 1]))
            self.assertFalse(replay(script, [0, -1]))
            self.assertFalse(replay(script, [1, 0]))
            self.assertFalse(replay(script, [0, -1, 1, 0]))

    def test_detached_values_are_distinct_and_chain_layout_is_unsupported(self):
        self.forth.write_text(detached_source(self.forth.read_text()), encoding='utf-8')
        with no_json():
            graph, sharing, source_id, compiled, mapping = compile_direct(self.forth)
            report, code = check_typed_model(compiled, {'z_re': 0, 'z_im': -1, 'b_re': 1, 'b_im': 0})
            self.assertEqual(code, 0, report)
            self.assertTrue(all(r['accepted'] for r in report['results']))
            self.assertEqual(mapping['status'], 'unsupported')
            model, _, variables, params, _, validated, _ = compiled
            chain = compile_assertion_mapping(model, variables, params, target='chain', typed_graph=validated)
            self.assertEqual(chain['status'], 'unsupported')

    def test_source_graph_and_runtime_mutations_are_bound_or_rejected(self):
        with no_json():
            graph, sharing, source_id, compiled, mapping = compile_direct(self.forth)
            original_id = compiled[-1]
            place = graph.places[0]
            changed = replace(place, metadata={**place.metadata, 'min': -9})
            changed_graph = replace(graph, places=(changed,) + graph.places[1:])
            updated = compile_typed_model(changed_graph, sharing, source_id=source_id, root=self.folder)
            self.assertNotEqual(original_id, updated[-1])
            bad = deepcopy(compiled[0])
            bad['rules'][0]['party'] = 'B'
            self.assertNotEqual(typed_model_digest(bad), original_id)
            with self.assertRaises(PathError):
                check_typed_model((bad,) + compiled[1:], {'z_re': 0, 'z_im': 1})
            transition = graph.transitions[0]
            unknown_arc = replace(transition.inputs[0], place='unknown')
            bad_graph = replace(graph, transitions=(replace(transition, inputs=(unknown_arc,) + transition.inputs[1:]),) + graph.transitions[1:])
            with self.assertRaises((CPNError, PathError)):
                compile_typed_model(bad_graph, sharing, source_id=source_id, root=self.folder)
        self.forth.write_text(self.forth.read_text() + '\n\\ identity change\n', encoding='utf-8')
        with no_json():
            _, _, source_id_2, compiled_2, mapping_2 = compile_direct(self.forth)
            self.assertNotEqual(source_id, source_id_2)
            self.assertNotEqual(original_id, compiled_2[-1])
            self.assertEqual(mapping['artifact'], mapping_2['artifact'])

    def test_restricted_graph_words_and_bad_edges_fail_closed(self):
        original = self.forth.read_text()
        cases = [
            ': cpn-place ( bytes cell cell -- ) drop drop drop ;\n: cpn-graph ( -- ) ;\n',
            'require other.fth\n: cpn-graph ( -- ) ;\n',
            ': cpn-graph ( -- ) bsv-empty drop ;\n',
            original.replace('    z-re -10 10 cpn-place', '    z-re -10 10 cpn-place\n    z-re -10 10 cpn-place', 1),
            original.replace(': port-re ', ': ghost ( -- bytes ) bytes-hex 67686f7374 ;\n: port-re ', 1).replace('port-re z-re arc', 'port-re ghost arc', 1),
        ]
        for source in cases:
            with self.subTest(source=source[:80]):
                self.forth.write_text(source, encoding='utf-8')
                with no_json(), self.assertRaises((CompileError, CPNError, PathError, ValueError)):
                    forth_cpn.load_forth_graph(self.forth)

    def test_require_in_rule_is_rejected_without_json(self):
        rule = self.folder / 'forth/a.fth'
        rule.write_text('require other.fth\n' + rule.read_text(), encoding='utf-8')
        with no_json(), self.assertRaisesRegex((CompileError, PathError, ValueError), '(?i)require'):
            compile_direct(self.forth)


if __name__ == '__main__':
    unittest.main()
