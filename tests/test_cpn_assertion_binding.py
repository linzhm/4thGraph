"""Exercise sharing and conjunction separately using the existing CPN IR.

All transactions in this file have synthetic, unfunded parents and are only
run in the pinned offline Script engine.
"""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import asm, encode_num, push
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.workflow.formula_constraints import check, compile_assertion_mapping, compile_model
from fourthgraph.workflow.path_verify import PathError

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'projects/workflow-examples/joint-complex-quadratic'


def has_chain_gang():
    try:
        from tx_engine import Tx  # noqa: F401
        return chain_metadata()['commit'] == CONTEXT_PIN
    except Exception:
        return False


def replay(script, values, *, raw_pushes=None):
    from fourthgraph.bsv.chain_gang import validate_at_heights
    from fourthgraph.bsv.differential import is_chain_gang_script_rejection

    parent = Transaction((Input(b'\x78' * 32, 0),), (Output(10000, script),))
    unlocking = (b''.join(push(encode_num(n)) for n in values)
                 if raw_pushes is None else raw_pushes)
    spend = Transaction((Input(parent.txid_wire(), 0, unlocking),),
                        (Output(9000, asm('OP_1')),))
    try:
        validate_at_heights(spend, (parent,), spend_height=4,
                            activation_height=2, utxo_heights=(3,))
    except ValueError as error:
        if not is_chain_gang_script_rejection(error):
            raise
        return False
    return True


class CpnSharingAndConjunctionTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix='4thgraph-cpn-assertions-')
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / 'example'
        shutil.copytree(EXAMPLE, self.folder)
        self.path = self.folder / 'two.json'

    def candidate(self, values):
        path = self.folder / 'candidate-test.json'
        path.write_text(json.dumps({'values': values}), encoding='utf-8')
        return path

    def check_values(self, values):
        return check(self.path, self.candidate(values))

    def disconnected_graph(self):
        disconnected = json.loads(self.path.read_text(encoding='utf-8'))
        places = disconnected['graph']['places']
        for old, new in (('z_re', 'b_re'), ('z_im', 'b_im')):
            place = deepcopy(next(item for item in places if item['name'] == old))
            place['name'] = new
            places.append(place)
        for transition in disconnected['graph']['transitions']:
            if transition['metadata']['party'] == 'B':
                for arc in transition['inputs']:
                    arc['place'] = {'z_re': 'b_re', 'z_im': 'b_im'}.get(arc['place'], arc['place'])
        disconnected['must_share'] = [
            [{'transition': f'{party}_{component}', 'port': port} for component in ('real', 'imag')]
            for party in ('a', 'b') for port in ('re', 'im')
        ]
        return disconnected

    def compile_script(self):
        model, runtime, variables, parameters, warnings = compile_model(self.path)
        self.assertEqual(warnings, [])
        mapping = compile_assertion_mapping(model, variables, parameters, target='script')
        self.assertEqual(mapping['status'], 'compiled', mapping)
        return model, runtime, mapping

    def test_shared_candidate_and_per_party_conjunction_are_distinct(self):
        expected = [(0, 1, 0, {'A': True, 'B': True}),
                    (0, -1, 1, {'A': True, 'B': False}),
                    (1, 0, 1, {'A': False, 'B': True})]
        for x, y, status, party_expected in expected:
            with self.subTest(z=(x, y)):
                result, code = self.check_values({'z_re': x, 'z_im': y})
                self.assertEqual(code, status, result)
                by_party = {}
                for row in result['results']:
                    by_party.setdefault(row['party'], []).append(row['accepted'])
                    self.assertTrue(row['forth_compiled_script_executed'])
                    self.assertEqual([arg['value'] for arg in row['arguments']], [x, y])
                self.assertEqual({p: all(v) for p, v in by_party.items()}, party_expected)

        # Keep the existing IR but disconnect B from A's z. Each party now
        # has a distinct source place, while the conjunction of four actual
        # compiled predicates is unchanged. A(-i) and B(1) both hold.
        original = json.loads(self.path.read_text(encoding='utf-8'))
        disconnected = self.disconnected_graph()
        self.path.write_text(json.dumps(disconnected), encoding='utf-8')
        result, code = self.check_values({'z_re': 0, 'z_im': -1, 'b_re': 1, 'b_im': 0})
        self.assertEqual(code, 0, result)
        self.assertTrue(all(row['accepted'] and row['forth_compiled_script_executed'] for row in result['results']))
        self.assertEqual([[a['value'] for a in row['arguments']] for row in result['results']],
                         [[0, -1], [0, -1], [1, 0], [1, 0]])

        # Requiring the original cross-party sharing on those distinct places
        # must fail at the compiler's wire check, even though AND was true.
        disconnected['must_share'] = original['must_share']
        self.path.write_text(json.dumps(disconnected), encoding='utf-8')
        with self.assertRaisesRegex(PathError, 'must_share'):
            self.check_values({'z_re': 0, 'z_im': -1, 'b_re': 1, 'b_im': 0})

        # The original shared-place graph does not accept a second assignment
        # masquerading as a different z for B.
        self.path.write_text(json.dumps(original), encoding='utf-8')
        with self.assertRaises(PathError):
            self.check_values({'z_re': 0, 'z_im': -1, 'b_re': 1, 'b_im': 0})

    @unittest.skipUnless(has_chain_gang(), 'requires pinned chain-gang')
    def test_local_a_and_b_really_accept_different_witnesses(self):
        model, runtime, _, _, _ = compile_model(self.path)
        # These are the original independently compiled A/B predicates, not a
        # duplicate handwritten formula or a mocked positive result.
        for row in model['rules']:
            with self.subTest(transition=row['transition']):
                z = (0, -1) if row['party'] == 'A' else (1, 0)
                self.assertTrue(replay(runtime[row['transition']][2], z))

    @unittest.skipUnless(has_chain_gang(), 'requires pinned chain-gang')
    def test_unguarded_diagnostic_proves_shared_stack_values(self):
        # Deliberately separate diagnostic control, not the compiler artifact:
        # share the top two stack items across all four source-derived rules,
        # but omit the production canonical/range guards. The leading [5,5] is
        # ignored by each predicate; this makes the negative cases below show
        # value sharing instead of merely failing an input-count check.
        model, runtime, _, _, _ = compile_model(self.path)
        predicates = [runtime[row['transition']][2] for row in model['rules']]
        diagnostic = b''.join(asm('OP_2DUP') + script + asm('OP_VERIFY')
                              for script in predicates[:-1]) + predicates[-1]
        self.assertTrue(replay(diagnostic, [5, 5, 0, 1]))
        self.assertFalse(replay(diagnostic, [0, -1, 1, 0]))
        self.assertFalse(replay(diagnostic, [1, 0, 0, -1]))

    def test_formal_mapping_references_real_source_ports_and_script_segments(self):
        model, runtime, mapping = self.compile_script()
        artifact = mapping['artifact']
        script = bytes.fromhex(artifact['script_hex'])
        self.assertEqual(len(script), artifact['bytes'])
        self.assertEqual(sha256(script).hexdigest(), artifact['sha256'])
        self.assertEqual(mapping['input_place_order'], ['z_re', 'z_im'])
        self.assertFalse(artifact['clean_stack_assumption'])
        self.assertEqual(len(mapping['edges']), 8)
        self.assertEqual({group['source_place'] for group in mapping['shared_values']}, {'z_re', 'z_im'})
        for group in mapping['shared_values']:
            self.assertEqual(len(group['consumers']), 4)
        by_transition = {row['transition']: row for row in model['rules']}
        self.assertEqual(mapping['conjunction']['semantic'], 'every predicate must accept')
        cursor = 0
        for segment in artifact['segments']:
            self.assertEqual(segment['start'], cursor)
            cursor = segment['end_exclusive']
        self.assertEqual(cursor, len(script))
        predicate_segments = [s for s in artifact['segments'] if s['kind'] == 'predicate']
        self.assertEqual(len(predicate_segments), 4)
        self.assertEqual([s['transition'] for s in predicate_segments], list(by_transition))
        for segment in predicate_segments:
            transition = segment['transition']
            self.assertEqual(segment['static_occurrences'], 1)
            self.assertEqual(script[segment['start']:segment['end_exclusive']], runtime[transition][2])
            self.assertEqual(segment['predicate_sha256'], by_transition[transition]['predicate_script_sha256'])
        for edge in mapping['edges']:
            source = by_transition[edge['consumer_transition']]['inputs'][edge['argument_index']]
            self.assertEqual((edge['source_place'], edge['consumer_port']), (source['place'], source['port']))
            references = edge['artifact_references']
            rule = by_transition[edge['consumer_transition']]
            ref = references['predicate']
            self.assertEqual(script[ref['start']:ref['end_exclusive']].hex(), rule['predicate_script_hex'])
            guard = references['input_guard']
            self.assertGreater(guard['end_exclusive'], guard['start'])
        self.assertIn('real-domain imaginary-zero condition', artifact['not_enforced'])
        self.assertIn('transaction or cross-input binding', artifact['not_enforced'])

        # Check the formal public compiler entry, not only a Python helper.
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn',
                   'evaluate-formulas', str(self.path), '--compile-assertions', '--target', 'script']
        run = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr or run.stdout)
        report = json.loads(run.stdout)
        self.assertEqual(report['status'], 'compiled')
        self.assertEqual(report['assertion_mapping']['artifact']['script_hex'], script.hex())

    @unittest.skipUnless(has_chain_gang(), 'requires pinned chain-gang')
    def test_official_compiled_script_enforces_shared_pair_and_and(self):
        from fourthgraph.bsv.evaluate import evaluate as evaluate_script
        from fourthgraph.bsv.script import decode_num

        _, _, mapping = self.compile_script()
        script = bytes.fromhex(mapping['artifact']['script_hex'])
        for stack, accepted in [([0, 1], True), ([0, -1], False), ([1, 0], False),
                                ([5, 5, 0, 1], True), ([0, -1, 1, 0], False),
                                ([1, 0, 0, -1], False)]:
            with self.subTest(stack=stack):
                self.assertEqual(replay(script, stack), accepted)
        # A caller's unrelated pre-existing prefix is left unchanged; it is
        # not treated as another assignment for one of the CPN consumers.
        prefix = [encode_num(5), encode_num(5)]
        stack, alt = evaluate_script(script, prefix + [encode_num(0), encode_num(1)])
        self.assertFalse(alt)
        self.assertEqual(stack[:2], prefix)
        self.assertEqual(decode_num(stack[-1]), 1)
        self.assertEqual(len(stack), 3)

        # Noncanonical encoding of zero is forbidden by the input guard.
        self.assertFalse(replay(script, [], raw_pushes=push(b'\x00') + push(encode_num(1))))

    @unittest.skipUnless(has_chain_gang(), 'requires pinned chain-gang')
    def test_actual_range_guard_is_not_just_a_failed_equation(self):
        # Shrink the declared re range, leaving both Forth sources and their
        # compiled predicates unchanged. i is then just outside the CPN
        # range: a no-range diagnostic passes and the real artifact rejects.
        spec = json.loads(self.path.read_text(encoding='utf-8'))
        next(p for p in spec['graph']['places'] if p['name'] == 'z_re')['metadata']['max'] = -1
        self.path.write_text(json.dumps(spec), encoding='utf-8')
        model, runtime, mapping = self.compile_script()
        predicates = [runtime[row['transition']][2] for row in model['rules']]
        unguarded = b''.join(asm('OP_2DUP') + x + asm('OP_VERIFY') for x in predicates[:-1]) + predicates[-1]
        self.assertTrue(replay(unguarded, [0, 1]))
        self.assertFalse(replay(bytes.fromhex(mapping['artifact']['script_hex']), [0, 1]))

    def test_mapping_fails_closed_on_model_and_runtime_mismatch(self):
        model, _, variables, parameters, _ = compile_model(self.path)
        # Runtime range arguments cannot produce different checks while
        # retaining a source model that declares the original range.
        altered_variables = dict(variables)
        altered_variables['z_re'] = (-100, 100)
        for target in ('local', 'script'):
            with self.subTest(target=target, change='range'), self.assertRaises(PathError):
                compile_assertion_mapping(model, altered_variables, parameters, target=target)
            with self.subTest(target=target, change='parameter'), self.assertRaises(PathError):
                compile_assertion_mapping(model, variables, {'unbound': 1}, target=target)

        # Ports must still refer to their actual source graph edges and each
        # compiled predicate must match its content hash.
        changed_graph = deepcopy(model)
        first = changed_graph['graph']['transitions'][0]['inputs'][0]
        first['place'] = 'z_im'
        with self.assertRaises((PathError, ValueError)):
            compile_assertion_mapping(changed_graph, variables, parameters, target='script')
        changed_rule = deepcopy(model)
        changed_rule['rules'][0]['inputs'][0]['port'] = 'different_port'
        with self.assertRaises((PathError, ValueError)):
            compile_assertion_mapping(changed_rule, variables, parameters, target='script')
        changed_code = deepcopy(model)
        changed_code['rules'][0]['predicate_script_hex'] = '51'
        with self.assertRaises((PathError, ValueError)):
            compile_assertion_mapping(changed_code, variables, parameters, target='script')

    def test_local_candidate_executes_each_predicate_once_and_checks_residual(self):
        from fourthgraph.workflow import formula_constraints as workflow

        model, runtime, _, _, _ = compile_model(self.path)
        expected_scripts = [runtime[row['transition']][2] for row in model['rules']]
        cases = [((0, 1), 0, [0, 0, 0, 0], [True, True, True, True]),
                 ((0, -1), 1, [0, 0, -2, 2], [True, True, False, False]),
                 ((1, 0), 1, [2, 0, 0, 0], [False, True, True, True])]
        for (x, y), expected_code, residuals, flags in cases:
            with self.subTest(candidate=(x, y)):
                with patch.object(workflow, 'evaluate_script', wraps=workflow.evaluate_script) as evaluator:
                    result, code = self.check_values({'z_re': x, 'z_im': y})
                self.assertEqual(code, expected_code, result)
                self.assertEqual(evaluator.call_count, len(expected_scripts))
                self.assertEqual([call.args[0] for call in evaluator.call_args_list], expected_scripts)
                self.assertTrue(all(callable(call.kwargs.get('observe_stack')) for call in evaluator.call_args_list))
                self.assertEqual([row['residual'] for row in result['results']], residuals)
                self.assertEqual([row['accepted'] for row in result['results']], flags)

        # A mismatched residual snapshot must not be concealed by a true final
        # flag.  The wrapper executes the real evaluator exactly once, then
        # deliberately corrupts the observed pre-suffix residual in transit.
        real_evaluator = workflow.evaluate_script
        def corrupt_residual(script, stack, *, observe_stack):
            observed = []
            result = real_evaluator(script, stack,
                                    observe_stack=lambda s, a: observed.append((list(s), list(a))))
            observed[-3][0][-1] = encode_num(123)
            for recorded_stack, recorded_alt in observed:
                observe_stack(recorded_stack, recorded_alt)
            return result
        with patch.object(workflow, 'evaluate_script', side_effect=corrupt_residual):
            with self.assertRaisesRegex(PathError, 'extracted formula differs'):
                self.check_values({'z_re': 0, 'z_im': 1})

    def test_long_predicate_observes_each_instruction_without_reexecution(self):
        from fourthgraph.bsv.script import script_operations
        from fourthgraph.workflow import formula_constraints as workflow

        # Keep the original A equation while extending its data-flow graph:
        # this exercises many generated instructions and live intermediate
        # stack slots, not a mock predicate or a repeated execution.
        source = self.folder / 'forth/a.fth'
        original = source.read_text(encoding='utf-8')
        needle = 're re int* im im int* int- 1 int+ ;'
        self.assertEqual(original.count(needle), 1)
        source.write_text(original.replace(needle, needle[:-2] + ' 0 int+' * 64 + ' ;'), encoding='utf-8')
        model, runtime, _, _, _ = compile_model(self.path)
        scripts = [runtime[row['transition']][2] for row in model['rules']]
        self.assertGreater(len(list(script_operations(scripts[0]))), 100)
        actual_evaluator = workflow.evaluate_script
        observed = []

        def counting_evaluator(script, stack, *, observe_stack):
            count = 0
            def count_and_forward(current_stack, current_alt):
                nonlocal count
                count += 1
                # This spy intentionally does not copy either live stack.
                observe_stack(current_stack, current_alt)
            result = actual_evaluator(script, stack, observe_stack=count_and_forward)
            observed.append((script, count))
            return result

        with patch.object(workflow, 'evaluate_script', side_effect=counting_evaluator) as evaluator:
            result, code = self.check_values({'z_re': 0, 'z_im': -1})
        self.assertEqual(code, 1, result)
        self.assertEqual(evaluator.call_count, len(scripts))
        self.assertEqual([script for script, _ in observed], scripts)
        self.assertEqual([count for _, count in observed],
                         [len(list(script_operations(script))) + 1 for script in scripts])
        self.assertEqual([row['residual'] for row in result['results']], [0, 0, -2, 2])
        self.assertEqual([row['accepted'] for row in result['results']], [True, True, False, False])

    def test_zero_comparison_suffix_must_start_on_instruction_boundaries(self):
        from fourthgraph.bsv.script import script_operations
        from fourthgraph.workflow import formula_constraints as workflow

        model, runtime, variables, parameters, warnings = compile_model(self.path)
        transition = model['rules'][0]['transition']
        formula, _, _ = runtime[transition]
        forged = dict(runtime)
        # The last bytes look like OP_0 OP_NUMEQUAL if interpreted without
        # regard to boundaries, but 0x00 is actually the PUSHDATA1 length.
        forged[transition] = (formula, b'\x4c', b'\x4c\x00\x9c')
        self.assertEqual(list(script_operations(forged[transition][2])), [b'\x4c\x00', b'\x9c'])
        with patch.object(workflow, 'compile_model',
                          return_value=(model, forged, variables, parameters, warnings)):
            with patch.object(workflow, 'evaluate_script', wraps=workflow.evaluate_script) as evaluator:
                with self.assertRaisesRegex(PathError, 'zero-comparison suffix.*instruction boundaries'):
                    self.check_values({'z_re': 0, 'z_im': 1})
                self.assertEqual(evaluator.call_count, 0)

    def test_unavailable_targets_reject_without_local_fallback(self):
        # The cross-transaction enforcement target is not implemented. A
        # wide model and disconnected places also exceed this narrow Script
        # target; neither may be labeled as a compiled local replacement.
        disconnected = self.disconnected_graph()
        self.path.write_text(json.dumps(disconnected), encoding='utf-8')
        wide = ROOT / 'projects/workflow-examples/joint-complex-quadratic-wide/two.json'
        for spec, target in ((self.path, 'script'), (EXAMPLE / 'two.json', 'chain'), (wide, 'script')):
            with self.subTest(spec=str(spec), target=target):
                command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn',
                           'evaluate-formulas', str(spec), '--compile-assertions', '--target', target]
                run = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, timeout=30)
                self.assertEqual(run.returncode, 2, run.stderr or run.stdout)
                result = json.loads(run.stdout)
                self.assertEqual(result['status'], 'unsupported')
                mapping = result['assertion_mapping']
                self.assertEqual(mapping['target'], target)
                self.assertIsNone(mapping['artifact'])
                self.assertIn('no local fallback', mapping['scope'])
                self.assertTrue(mapping['diagnostics'])
                self.assertTrue(all('not emitted' in e['enforcement'] for e in mapping['edges']))

    @unittest.skipUnless(has_chain_gang(), 'requires pinned chain-gang')
    def test_changing_only_b_forth_moves_common_root_to_minus_i(self):
        from fourthgraph.workflow.complex_quadratic import describe

        before_a = (self.folder / 'forth/a.fth').read_bytes()
        before_graph = self.path.read_bytes()
        source_b = self.folder / 'forth/b.fth'
        before_b = source_b.read_text(encoding='utf-8')
        self.assertIn('int- re int- im int+ ;', before_b)
        self.assertIn('2 re int* im int* re int- im int- 1 int+ ;', before_b)
        changed = (before_b.replace('int- re int- im int+ ;', 'int- re int- im int- ;')
                   .replace('2 re int* im int* re int- im int- 1 int+ ;',
                            '2 re int* im int* re int+ im int- 1 int- ;')
                   .replace('z-i times z-1', 'z+i times z-1')
                   .replace('z*z - z - i*z + i', 'z*z - z + i*z - i'))
        source_b.write_text(changed, encoding='utf-8')
        self.assertEqual((self.folder / 'forth/a.fth').read_bytes(), before_a)
        self.assertEqual(self.path.read_bytes(), before_graph)
        _, quadratic, _, _ = describe(self.path, 'complex')
        self.assertEqual(quadratic['rules'][1]['coefficients'], [[1, 0], [-1, 1], [0, -1]])
        model, _, mapping = self.compile_script()
        script = bytes.fromhex(mapping['artifact']['script_hex'])
        self.assertTrue(replay(script, [0, -1]))
        self.assertFalse(replay(script, [0, 1]))
        self.assertTrue(replay(script, [7, 8, 0, -1]))
        self.assertEqual({r['party'] for r in model['rules']}, {'A', 'B'})
