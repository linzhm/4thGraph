"""Replay a solver-derived integer candidate in a synthetic BSV transaction.

The rational completeness certificate is checked off chain. The separate
transaction replay verifies only the submitted integer witness and the narrow
relative-sibling/output Script policy, against synthetic, unfunded parents.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from fourthgraph.bsv.script import asm
from fourthgraph.compiler.source import CompileError
from fourthgraph.workflow.formula_constraints import _digest, compile_model
from fourthgraph.workflow.joint_binding import check as check_bound
from fourthgraph.workflow.linear_solver import solve
from fourthgraph.workflow.logical_cpn import CPNError
from fourthgraph.workflow.path_verify import PathError
from fourthgraph.workflow.semantic_cpn import SemanticError


def _predicates(spec_path, solver_report):
    model, runtime, variables, parameters, warnings = compile_model(spec_path)
    if _digest(model) != solver_report['source_model_sha256']:
        raise PathError('Forth/CPN source model changed after solver verification')
    order = solver_report['variable_order']
    if list(variables) != order or len(order) != 2 or len(model['rules']) != 2:
        raise PathError('transaction profile requires two ordered variables and two formula transitions')
    root = Path(spec_path).resolve().parent
    compiled, evidence = [], []
    for rule in model['rules']:
        formula, _, _ = runtime[rule['transition']]
        places = [item['place'] for item in rule['inputs']]
        free = [place for place in places if place in variables]
        if free != order or any(place not in variables and place not in parameters for place in places):
            raise PathError('each transaction rule must read the same two variables in their declared order')
        for index in reversed(range(len(places))):
            if places[index] in parameters:
                formula = formula.bind_input(index, parameters[places[index]])
        if formula.input_count != 2:
            raise PathError('parameter binding did not leave exactly two witness inputs')
        predicate = formula.lower()[0] + asm('OP_0 OP_NUMEQUAL')
        source_path = (root / rule['source']).resolve(strict=True)
        compiled.append({'path': str(source_path), 'source_sha256': rule['source_sha256'],
                         'word': rule['formula'], 'script': predicate})
        evidence.append({'transition': rule['transition'], 'word': rule['formula'],
                         'source': rule['source'], 'source_sha256': rule['source_sha256'],
                         'input_places': places, 'predicate_script_hex': predicate.hex(),
                         'predicate_script_sha256': sha256(predicate).hexdigest()})
    return compiled, variables, warnings, evidence


def replay(spec_path, expected_model, *, gforth='gforth', checker_sha256=None,
           parent_policy='relative', expected_parent=None, diagnostic_witness=None,
           diagnostic_output_state=None):
    solver, code = solve(spec_path, expected_model, gforth=gforth, checker_sha256=checker_sha256)
    if code:
        return {'status': solver['status'], 'solver': solver, 'transaction_replay': None}, code
    claim = solver['verification']['completeness_check']['claim']
    if claim['kind'] != 'unique' or claim['denominator'] != 1:
        return {'status': 'unsupported', 'reason': 'transaction profile requires a WASM-verified unique integer point',
                'solver': solver, 'transaction_replay': None}, 2
    actual = claim['point']
    compiled, domains, warnings, predicates = _predicates(spec_path, solver)
    witness = list(actual if diagnostic_witness is None else diagnostic_witness)
    output_state = list(witness if diagnostic_output_state is None else diagnostic_output_state)
    if len(witness) != 2 or len(output_state) != 2:
        raise PathError('transaction witness and output state must each have two values')
    for name, value in zip(solver['variable_order'], witness, strict=True):
        low, high = domains[name]
        if type(value) is not int or not low <= value <= high or not 0 <= value < 1 << 32:
            raise PathError(f'{name}: transaction witness is outside the declared domain or uint32 profile')
    diagnostic = diagnostic_witness is not None or diagnostic_output_state is not None
    candidate = {'schema_version': 1,
                 'inputs': [{'port': 'input_a', 'parent': 'primary', 'vout': 0, 'witness': witness},
                            {'port': 'input_b', 'parent': 'primary', 'vout': 1, 'witness': witness}],
                 'outputs': [{'amount': 9000, 'lock': 'dead-end', 'state': output_state}]}
    with TemporaryDirectory(prefix='4thgraph-linear-transaction-') as directory:
        path = Path(directory) / 'candidate.json'
        path.write_text(json.dumps(candidate, sort_keys=True) + '\n', encoding='utf-8')
        transaction, code = check_bound(None, None, path, parent_policy=parent_policy,
                                        expected_parent=expected_parent, compiled_rules=compiled)
    result = {'status': transaction['status'], 'solver': solver,
              'solver_candidate': {'variable_order': solver['variable_order'], 'values': actual,
                                   'source': 'WASM-verified Forth solver claim'},
              'candidate': candidate if transaction.get('candidate') != 'not_read' else None,
              'diagnostic': {'enabled': diagnostic, 'witness_override': diagnostic_witness,
                             'output_state_override': diagnostic_output_state,
                             'scope': 'explicit test override; fresh transaction and preimages' if diagnostic else None},
              'source_compilation': {'source_model_sha256': solver['source_model_sha256'],
                                     'predicates': predicates, 'wiring_warnings': warnings},
              'transaction_replay': transaction,
              'scope': {'certificate': 'off-chain rational completeness; no on-chain completeness proof',
                        'transaction': 'offline replay against synthetic unfunded parents; not settlement',
                        'ranges': 'source variable bounds checked by host; chain locks enforce uint32 only',
                        'authorization': 'none; no independently approved parent anchor',
                        'continuation': 'output is intentionally unspendable'}}
    return result, code


def main(argv=None):
    parser = argparse.ArgumentParser(prog='4thgraph cpn replay-linear-transaction', description=__doc__)
    parser.add_argument('spec', type=Path, help='source-bound Forth and CPN instance')
    parser.add_argument('--expected-model-sha256', required=True, help='independently approved Q model digest')
    parser.add_argument('--gforth', default='gforth', help='local Gforth executable')
    parser.add_argument('--checker-sha256', help='optional approved compiled WASM checker digest')
    parser.add_argument('--parent-policy', choices=('relative', 'anchored'), default='relative')
    parser.add_argument('--expected-parent', help='caller-supplied parent txid; does not establish trust')
    parser.add_argument('--diagnostic-witness', nargs=2, type=int, metavar=('X', 'Y'),
                        help='test-only witness override; rebuild the transaction and preimages')
    parser.add_argument('--diagnostic-output-state', nargs=2, type=int, metavar=('X', 'Y'),
                        help='test-only output override; rebuild the transaction and preimages')
    args = parser.parse_args(argv)
    try:
        report, code = replay(args.spec, args.expected_model_sha256, gforth=args.gforth,
                              checker_sha256=args.checker_sha256, parent_policy=args.parent_policy,
                              expected_parent=args.expected_parent, diagnostic_witness=args.diagnostic_witness,
                              diagnostic_output_state=args.diagnostic_output_state)
    except (PathError, CPNError, SemanticError, CompileError, OSError, ImportError, ValueError,
            TypeError, KeyError, UnicodeError, RuntimeError) as error:
        report, code = {'status': 'error', 'reason': str(error)}, 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return code
