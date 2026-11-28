"""K=2**40: exercise the existing wide Script and Forth reference paths."""
from copy import deepcopy
import importlib.util
from itertools import product
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.workflow.complex_quadratic import describe
from fourthgraph.workflow.formula_constraints import _digest, check as check_formulas
from fourthgraph.workflow.path_verify import PathError


ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / 'projects/workflow-examples/joint-complex-quadratic-wide/two.json'
K = 1 << 40
K_SQUARED = 1 << 80
GFORTH = os.environ.get('GFORTH', 'gforth')


def chain_available():
    try:
        import tx_engine  # noqa: F401
        from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
        return chain_metadata()['commit'] == CONTEXT_PIN
    except Exception:
        return False


def wide_model_and_certificate(domain='complex'):
    _, model, _, _ = describe(SPEC, domain, coefficient_limit=1 << 120)
    digest = _digest(model)
    certificate = {'schema': '4thgraph.gaussian-roots/1', 'model_sha256': digest,
                   'rules': [{'name': 'A', 'roots': [[0, K], [0, -K]]},
                             {'name': 'B', 'roots': [[0, K], [1, 0]]}],
                   'intersection': [[0, K]] if domain == 'complex' else []}
    return model, certificate, digest


class WideModelTests(unittest.TestCase):
    def test_source_normalization_keeps_full_2_pow_80_coefficient(self):
        source, model, variables, _ = describe(SPEC, 'complex', coefficient_limit=1 << 120)
        self.assertEqual(model['rules'][0]['coefficients'], [[1, 0], [0, 0], [K_SQUARED, 0]])
        self.assertEqual(model['rules'][1]['coefficients'], [[1, 0], [-1, -K], [0, K]])
        self.assertEqual(variables['z_re'], (-K, K))
        self.assertEqual(variables['z_im'], (-K, K))
        self.assertEqual(source['numeric_semantics'],
                         'bounded integer inputs; exact integer add/subtract/multiply; zero residual')
        self.assertGreater(K_SQUARED, (1 << 63) - 1)

    def test_existing_wasm_wire_refuses_2_pow_80_before_execution(self):
        from fourthgraph.workflow.gaussian_certificate import verify

        model, certificate, digest = wide_model_and_certificate()
        # The old wire format is i64, so an exact 2**80 coefficient must be
        # refused while encoding, before any independent WASM claim exists.
        with self.assertRaisesRegex(PathError, 'signed 64-bit integer'):
            verify(model, certificate, digest)

    def test_wide_roots_are_checked_by_rule_id_and_normalized_only_on_host(self):
        from fourthgraph.workflow.complex_wide_reference import verify_host_reference

        model, certificate, digest = wide_model_and_certificate()
        baseline, code = verify_host_reference(model, certificate, digest)
        self.assertEqual(code, 0, baseline)
        self.assertEqual(baseline['status'], 'host_reference_valid')
        self.assertEqual(baseline['backend'], 'host_reference_not_independent')
        self.assertEqual(baseline['normalized']['intersection'], [[0, K]])
        for swap_rules, swap_a, swap_b in product((False, True), repeat=3):
            with self.subTest(swap_rules=swap_rules, swap_a=swap_a, swap_b=swap_b):
                altered = deepcopy(certificate)
                if swap_a:
                    altered['rules'][0]['roots'].reverse()
                if swap_b:
                    altered['rules'][1]['roots'].reverse()
                if swap_rules:
                    altered['rules'].reverse()
                report, code = verify_host_reference(model, altered, digest)
                self.assertEqual(code, 0, report)
                self.assertEqual(report['status'], 'host_reference_valid')
                self.assertEqual(report['backend'], 'host_reference_not_independent')
                self.assertEqual(report['normalized'], baseline['normalized'])
        real, proof, real_digest = wide_model_and_certificate('real')
        report, code = verify_host_reference(real, proof, real_digest)
        self.assertEqual(code, 0, report)
        self.assertEqual(report['normalized']['intersection'], [])
        report, code = verify_host_reference(real, certificate, real_digest)
        self.assertNotEqual(code, 0, report)
        self.assertNotEqual(report['status'], 'host_reference_valid')

    def test_invalid_wide_claims_never_become_a_verified_empty_set(self):
        from fourthgraph.workflow.complex_wide_reference import verify_host_reference

        model, certificate, digest = wide_model_and_certificate()
        for change in ('wrong_id', 'duplicate_id', 'missing_rule', 'wrong_binding',
                       'missing_root', 'duplicate_root', 'missing_common', 'above_range'):
            altered = deepcopy(certificate)
            if change == 'wrong_id':
                altered['rules'][1]['name'] = 'C'
            elif change == 'duplicate_id':
                altered['rules'][1]['name'] = 'A'
            elif change == 'missing_rule':
                altered['rules'].pop()
            elif change == 'wrong_binding':
                altered['rules'][0]['roots'], altered['rules'][1]['roots'] = (
                    altered['rules'][1]['roots'], altered['rules'][0]['roots'])
            elif change == 'missing_root':
                altered['rules'][0]['roots'].pop()
            elif change == 'duplicate_root':
                altered['rules'][0]['roots'][1] = [0, K]
            elif change == 'missing_common':
                altered['intersection'] = []
            else:
                altered['rules'][0]['roots'][0] = [0, K + 1]
            with self.subTest(change=change):
                report, code = verify_host_reference(model, altered, digest)
                self.assertNotEqual(code, 0, report)
                self.assertNotEqual(report['status'], 'host_reference_valid')
                self.assertEqual(report['backend'], 'host_reference_not_independent')
                self.assertNotIn('normalized', report)
                if change == 'above_range':
                    self.assertEqual(report['status'], 'unsupported')


@unittest.skipUnless(shutil.which(GFORTH), 'requires a 64-bit Gforth')
class WideForthAndScriptTests(unittest.TestCase):
    def test_actual_forth_double_cells_match_compiled_script_residuals(self):
        from fourthgraph.workflow.wide_forth import evaluate

        points = [((0, K), [0, 0, 0, 0]),
                  ((0, -K), [0, 0, -2 * K_SQUARED, 2 * K]),
                  ((1, 0), [K_SQUARED + 1, 0, 0, 0]),
                  ((0, 0), [K_SQUARED, 0, 0, K])]
        with TemporaryDirectory(prefix='4thgraph-wide-compare-') as directory:
            candidate = Path(directory) / 'candidate.json'
            for (real, imag), expected in points:
                with self.subTest(point=(real, imag)):
                    candidate.write_text(json.dumps({'values': {'z_re': real, 'z_im': imag}}), encoding='utf-8')
                    forth = evaluate(real, imag, gforth=GFORTH)
                    script, _ = check_formulas(SPEC, candidate)
                    self.assertEqual([item['residual'] for item in forth['results']], expected)
                    self.assertEqual([item['residual'] for item in script['results']], expected)
                    self.assertTrue(all(item['forth_compiled_script_executed'] for item in script['results']))
        # Boundary rejection is neither a false finite result nor no solution.
        for point in ((K + 1, 0), (0, -K - 1)):
            with self.subTest(point=point), self.assertRaises(PathError):
                evaluate(*point, gforth=GFORTH)


@unittest.skipUnless(shutil.which(GFORTH) and chain_available(), 'requires Gforth and pinned chain-gang')
class WideEndToEndTests(unittest.TestCase):
    def test_chain_gang_compares_exact_2_pow_80_script_result(self):
        from fourthgraph.bsv.chain_gang import validate_at_heights
        from fourthgraph.bsv.differential import is_chain_gang_script_rejection
        from fourthgraph.bsv.evaluate import evaluate as evaluate_script
        from fourthgraph.bsv.script import asm, decode_num, encode_num, number, push
        from fourthgraph.bsv.transaction import Input, Output, Transaction
        from fourthgraph.compiler.script_builder import ScriptBuilder

        # Reuse the existing typed Forth -> Script compiler. The arithmetic
        # fragment leaves x*x on the stack; its equality guard compares the
        # actual computed 11-byte ScriptNum directly to 2**80.
        source = '''range: component script-int -1099511627776 1099511627777 ;
range: wide script-int -1208925819614629174706176 1208925819614629174706177 ;
formula: square ( component -- wide ) {: x :} x x int* ;
'''
        fragment = ScriptBuilder(source).emit('square', b'')
        stack, alt = evaluate_script(fragment, [encode_num(K)])
        self.assertFalse(alt)
        self.assertEqual(len(stack), 1)
        self.assertEqual(decode_num(stack[0]), K_SQUARED)
        self.assertEqual(len(stack[0]), 11)
        cases = [(K, K_SQUARED, True), (K - 1, K_SQUARED, False),
                 (K, K_SQUARED + 1, False)]
        for value, expected, accepted in cases:
            with self.subTest(value=value, expected=expected):
                lock = fragment + number(expected) + asm('OP_NUMEQUAL')
                if value == K and expected == K_SQUARED:
                    self.assertEqual(lock.hex(), '7678957677770b00000000000000000000019c')
                    self.assertEqual(len(lock), 19)
                # Reconstruct each entire synthetic spend, including a fresh
                # parent if the constant changes. There is no stale signature
                # or reused preimage in this unsigned diagnostic.
                parent = Transaction((Input(b'\x73' * 32, 0),), (Output(10000, lock),))
                spend = Transaction((Input(parent.txid_wire(), 0, push(encode_num(value))),),
                                    (Output(9000, asm('OP_1')),))
                try:
                    validate_at_heights(spend, (parent,), spend_height=4,
                                        activation_height=2, utxo_heights=(3,))
                except ValueError as error:
                    self.assertFalse(accepted, error)
                    self.assertTrue(is_chain_gang_script_rejection(error), error)
                else:
                    self.assertTrue(accepted)

    def test_wide_cli_certificate_order_is_normalized_without_a_wasm_claim(self):
        _, original, digest = wide_model_and_certificate()
        reversed_certificate = deepcopy(original)
        reversed_certificate['rules'].reverse()
        for rule in reversed_certificate['rules']:
            rule['roots'].reverse()
        with TemporaryDirectory(prefix='4thgraph-wide-order-') as directory:
            outputs = []
            for index, cert in enumerate((original, reversed_certificate)):
                path = Path(directory) / f'certificate-{index}.json'
                path.write_text(json.dumps(cert), encoding='utf-8')
                command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn',
                           'evaluate-complex-wide', str(SPEC), str(path),
                           str(SPEC.parent / 'candidates/ki.json'), '--domain', 'complex',
                           '--expected-model-sha256', digest, '--gforth', GFORTH]
                run = subprocess.run(command, cwd=ROOT, env=os.environ.copy(), text=True,
                                     capture_output=True, timeout=30)
                self.assertTrue(run.stdout, run.stderr)
                result = json.loads(run.stdout)
                self.assertEqual(run.returncode, 0, result)
                self.assertEqual(result['status'], 'accepted')
                self.assertEqual(result['host_reference']['backend'], 'host_reference_not_independent')
                self.assertEqual(result['independent_wasm']['status'], 'unsupported')
                self.assertFalse(result['independent_wasm']['wasm_executed'])
                outputs.append(result)
            self.assertEqual(outputs[0]['host_reference']['normalized'],
                             outputs[1]['host_reference']['normalized'])

    def test_actual_cli_probes_four_candidates_with_fresh_script_and_wasm_boundary(self):
        from fourthgraph.bsv.chain_gang import validate_at_heights
        from fourthgraph.bsv.differential import is_chain_gang_script_rejection
        from fourthgraph.bsv.script import encode_num, push
        from fourthgraph.bsv.transaction import Transaction

        source, model, _, _ = describe(SPEC, 'complex', coefficient_limit=1 << 120)
        digest = _digest(model)
        certificate = SPEC.parent / 'certificates/complex.json'
        expected_points = [
            ('ki', (0, K), [0, 0, 0, 0], [True, True, True, True], 0),
            ('minus-ki', (0, -K), [0, 0, -2 * K_SQUARED, 2 * K], [True, True, False, False], 1),
            ('one', (1, 0), [K_SQUARED + 1, 0, 0, 0], [False, True, True, True], 1),
            ('zero', (0, 0), [K_SQUARED, 0, 0, K], [False, True, True, False], 1),
        ]
        for candidate_name, point, expected, accepted, expected_code in expected_points:
            with self.subTest(candidate=candidate_name):
                command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn',
                           'evaluate-complex-wide', str(SPEC), str(certificate),
                           str(SPEC.parent / 'candidates' / (candidate_name + '.json')),
                           '--domain', 'complex', '--expected-model-sha256', digest,
                           '--gforth', GFORTH]
                run = subprocess.run(command, cwd=ROOT, env=os.environ.copy(), text=True,
                                     capture_output=True, timeout=30)
                self.assertTrue(run.stdout, run.stderr)
                report = json.loads(run.stdout)
                self.assertEqual(run.returncode, expected_code, report)
                self.assertEqual(report['candidate'], {'z_re': point[0], 'z_im': point[1]})
                self.assertEqual(report['forth_reference']['backend'], 'gforth-double-cell')
                self.assertEqual([r['residual'] for r in report['forth_reference']['results']], expected)
                self.assertEqual([r['residual'] for r in report['script']['results']], expected)
                self.assertEqual(report['host_reference']['backend'], 'host_reference_not_independent')
                self.assertEqual(report['host_reference']['normalized']['intersection'], [[0, K]])
                self.assertEqual(report['independent_wasm']['status'], 'unsupported')
                self.assertFalse(report['independent_wasm']['wasm_executed'])
                rows = report['chain_gang']['probes']
                self.assertEqual(len(rows), 4)
                for index, row in enumerate(rows):
                    with self.subTest(candidate=candidate_name, transition=row['transition']):
                        parent = Transaction.parse(bytes.fromhex(row['parent_hex']))
                        spend = Transaction.parse(bytes.fromhex(row['spend_hex']))
                        self.assertEqual(parent.outputs[0].script.hex(), source['rules'][index]['predicate_script_hex'])
                        self.assertEqual(spend.inputs[0].txid, parent.txid_wire())
                        self.assertEqual(spend.inputs[0].vout, 0)
                        self.assertEqual(spend.inputs[0].script,
                                         b''.join(push(encode_num(n)) for n in point))
                        self.assertEqual(row['status'], 'passed' if accepted[index] else 'rejected')
                        try:
                            validate_at_heights(spend, (parent,), spend_height=4,
                                                activation_height=2, utxo_heights=(3,))
                        except ValueError as error:
                            self.assertFalse(accepted[index], error)
                            self.assertTrue(is_chain_gang_script_rejection(error), error)
                        else:
                            self.assertTrue(accepted[index], row)

    def test_domain_and_bounds_fail_before_executing_diagnostic_scripts(self):
        from fourthgraph.workflow.complex_wide_reference import run

        model, certificate, digest = wide_model_and_certificate('real')
        candidate = SPEC.parent / 'candidates/ki.json'
        report, code = run(SPEC, certificate, candidate, expected_model=digest, domain='real', gforth=GFORTH)
        self.assertEqual(code, 1, report)
        self.assertEqual(report['status'], 'rejected')
        self.assertEqual(report['stage'], 'domain')
        self.assertNotIn('chain_gang', report)
        model, certificate, digest = wide_model_and_certificate()
        report, code = run(SPEC, certificate, SPEC.parent / 'candidates/ki.json',
                           expected_model='0' * 64, gforth=GFORTH)
        self.assertEqual(code, 1, report)
        self.assertEqual(report['status'], 'rejected')
        self.assertEqual(report['stage'], 'model_approval')
        self.assertNotIn('chain_gang', report)
        with TemporaryDirectory(prefix='4thgraph-wide-bound-') as directory:
            candidate = Path(directory) / 'candidate.json'
            candidate.write_text(json.dumps({'values': {'z_re': K + 1, 'z_im': 0}}), encoding='utf-8')
            report, code = run(SPEC, certificate, candidate, expected_model=digest, gforth=GFORTH)
        self.assertEqual(code, 2, report)
        self.assertEqual(report['status'], 'unsupported')
        self.assertEqual(report['stage'], 'candidate')
        self.assertNotIn('chain_gang', report)


if __name__ == '__main__':
    unittest.main()
