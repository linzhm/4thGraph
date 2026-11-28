"""Bind a source-derived linear rule package to actual funding bytes and replay.

This deliberately supports only the existing two-sibling relative PELS locks:
roles are vouts 0 and 1 and the sole output is a 9000-satoshi dead end whose
state equals the witness. It is an offline experiment, not a wallet.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.differential import is_chain_gang_script_rejection
from fourthgraph.bsv.script import encode_num, push
from fourthgraph.bsv.transaction import Input, Transaction, preimage_forkid
from fourthgraph.compiler.source import CompileError
from fourthgraph.workflow.formula_constraints import _digest
from fourthgraph.workflow.joint_binding import _compile_predicate_lock, _output
from fourthgraph.workflow.linear_certificate import _hex_digest
from fourthgraph.workflow.linear_constraints import describe
from fourthgraph.workflow.linear_solver import solve
from fourthgraph.workflow.linear_transaction import _predicates
from fourthgraph.workflow.logical_cpn import CPNError
from fourthgraph.workflow.path_verify import PathError, _read
from fourthgraph.workflow.protocol import BINDING_CODE, FLAG
from fourthgraph.workflow.semantic_cpn import SemanticError


def _refusal(reason, *, stage='lock_binding', details=None):
    report = {'status': 'binding_rejected', 'stage': stage, 'reason': reason,
              'solver': None, 'transaction': None}
    if details is not None:
        report['details'] = details
    return report, 2


def spend(spec_path, funding_path, expected_model, *, a_vout, b_vout, target_state,
          target_amount, gforth='gforth', checker_sha256=None, parent_policy='relative',
          expected_parent=None, diagnostic_witness=None):
    if expected_parent is not None and not re.fullmatch(r'[0-9a-f]{64}', expected_parent):
        raise PathError('expected parent must be a display-order lowercase txid')
    if parent_policy != 'relative':
        return {'status': 'compile_rejected', 'stage': 'policy', 'parent_policy': parent_policy,
                'reason': 'designated_parent_not_enforced; trusted_anchor_not_established',
                'expected_parent': {'txid': expected_parent, 'trusted': False, 'on_chain_binding': 'not_established'},
                'solver': None, 'transaction': None}, 2
    if expected_parent is not None:
        raise PathError('an expected parent is only meaningful for anchored policy')
    _hex_digest(expected_model, 'independently expected model digest')
    raw = _read(Path(funding_path), 1024 * 1024)
    try:
        funding = Transaction.parse(raw)
    except ValueError as error:
        return _refusal(f'invalid or noncanonical funding transaction: {error}', stage='funding_parse')
    if (a_vout, b_vout) != (0, 1):
        return _refusal('this template requires role A at vout 0 and role B at vout 1')
    if len(funding.outputs) < 2:
        return _refusal('funding transaction does not contain both designated outputs')
    try:
        source, linear, _, _, warnings = describe(spec_path, 'rational')
        model_hash, source_hash = _digest(linear), _digest(source)
        if model_hash != expected_model:
            return _refusal('compiled rule package does not match the independently expected model digest')
        variables = linear['domain']['variables']
        compiled, domains, _, evidence = _predicates(spec_path, {'source_model_sha256': source_hash,
                                                                   'variable_order': variables})
    except (PathError, CPNError, SemanticError, CompileError, OSError, ValueError,
            TypeError, KeyError, UnicodeError) as error:
        return _refusal(f'unsupported or invalid rule package: {error}')
    bound = []
    for index, rule in enumerate(compiled):
        expected_lock, _ = _compile_predicate_lock(rule['script'], index, role_count=2)
        actual_lock = funding.outputs[index].script
        if expected_lock != actual_lock:
            return _refusal(f'funding output {index} does not match the reconstructed source-bound lock',
                            details={'vout': index, 'actual_lock_sha256': sha256(actual_lock).hexdigest(),
                                     'reconstructed_lock_sha256': sha256(expected_lock).hexdigest()})
        bound.append({'vout': index, 'amount': funding.outputs[index].value,
                      'script_hex': actual_lock.hex(), 'script_sha256': sha256(actual_lock).hexdigest(),
                      'source': evidence[index]})
    lock_binding = {'status': 'matched', 'method': 'exact complete scriptPubKey byte equality after source compilation',
                    'template': 'two-role relative sibling PELS; roles fixed at vouts 0,1',
                    'interpretation': 'coefficients and parameters come from the matched rule package; no arbitrary Script decompilation',
                    'model_sha256': model_hash, 'source_model_sha256': source_hash,
                    'variable_order': variables, 'rows': linear['rows'], 'outputs': bound,
                    'wiring_warnings': warnings}
    target = _output({'amount': target_amount, 'lock': 'dead-end', 'state': list(target_state)})
    if target_amount != 9000:
        return {'status': 'unsupported', 'stage': 'spend_target', 'reason': 'template requires a sole 9000-satoshi output',
                'lock_binding': lock_binding, 'solver': None, 'transaction': None}, 2
    if funding.outputs[0].value + funding.outputs[1].value < target.value:
        return {'status': 'unsupported', 'stage': 'spend_target', 'reason': 'output exceeds actual funding values',
                'lock_binding': lock_binding, 'solver': None, 'transaction': None}, 2
    solved, code = solve(spec_path, expected_model, gforth=gforth, checker_sha256=checker_sha256)
    if code:
        return {'status': solved['status'], 'stage': 'solver', 'lock_binding': lock_binding,
                'solver': solved, 'transaction': None}, code
    if solved['source_model_sha256'] != source_hash:
        raise PathError('source model changed after matching funding locks')
    claim = solved['verification']['completeness_check']['claim']
    if claim['kind'] != 'unique' or claim['denominator'] != 1:
        return {'status': 'unsupported', 'stage': 'solver',
                'reason': 'transaction profile requires a WASM-verified unique integer point',
                'lock_binding': lock_binding, 'solver': solved, 'transaction': None}, 2
    solution = claim['point']
    witness = list(solution if diagnostic_witness is None else diagnostic_witness)
    if len(witness) != 2:
        raise PathError('witness requires exactly two values')
    for name, value in zip(variables, witness, strict=True):
        low, high = domains[name]
        if type(value) is not int or not low <= value <= high or not 0 <= value < 1 << 32:
            raise PathError(f'{name}: witness is outside source domain or uint32 profile')
    meta = chain_metadata()
    if meta.get('commit') != CONTEXT_PIN:
        raise PathError('chain-gang does not match the required pin')
    from fourthgraph.bsv.chain_gang import validate_at_heights
    spend_tx = Transaction(tuple(Input(funding.txid_wire(), n) for n in (0, 1)), (target,))
    preimages = []
    for index in range(2):
        preimage = preimage_forkid(spend_tx, index, funding.outputs[index].value, BINDING_CODE, FLAG)
        preimages.append(preimage)
        spend_tx = spend_tx.with_script(index, b''.join(push(encode_num(v)) for v in witness) + push(preimage))
    for index, preimage in enumerate(preimages):
        if preimage != preimage_forkid(spend_tx, index, funding.outputs[index].value, BINDING_CODE, FLAG):
            raise PathError('transaction preimage changed during assembly')
    try:
        validate_at_heights(spend_tx, (funding,), spend_height=4, activation_height=2, utxo_heights=(3, 3))
        accepted, reason = True, None
    except ValueError as error:
        if not is_chain_gang_script_rejection(error):
            raise
        accepted, reason = False, str(error)
    roles = [{'vin': index, 'funding_outpoint': f'{funding.txid()}:{index}',
              'funding_amount': funding.outputs[index].value, 'witness': witness,
              'script_sig_hex': spend_tx.inputs[index].script.hex(), 'preimage_hex': preimages[index].hex(),
              'sighash': 'FORKID|ALL (0x41)'} for index in range(2)]
    return {'status': 'chain_passed' if accepted else 'chain_rejected',
            'parent_policy': 'relative', 'funding': {'raw_hex': raw.hex(), 'txid': funding.txid(),
                'selected_outputs': bound}, 'lock_binding': lock_binding, 'solver': solved,
            'solver_candidate': {'variable_order': variables, 'values': solution},
            'diagnostic': {'enabled': diagnostic_witness is not None, 'witness_override': diagnostic_witness},
            'transaction': {'status': 'passed' if accepted else 'rejected', 'reason': reason,
                'raw_hex': spend_tx.serialize().hex(), 'txid': spend_tx.txid(), 'chain_gang': meta,
                'inputs': roles, 'outputs': [{'vout': 0, 'amount': target.value, 'script_hex': target.script.hex(),
                                              'state': list(target_state)}]},
            'scope': {'funding': 'caller-supplied raw transaction; no inclusion, unspentness, or asset-status proof',
                'authorization': 'no holder authorization or externally approved parent anchor',
                'certificate': 'WASM verified Q completeness off chain; no on-chain completeness proof',
                'output': 'single specified 9000-satoshi dead-end state output, not a live successor',
                'ranges': 'source variable ranges checked by host; locking Script enforces uint32',
                'settlement': 'offline replay; no network access or broadcast'}}, 0 if accepted else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog='4thgraph cpn spend-linear-raw', description=__doc__)
    parser.add_argument('spec', type=Path, help='source-bound Forth/CPN rule package')
    parser.add_argument('--funding-raw', required=True, type=Path, help='binary canonical funding transaction bytes')
    parser.add_argument('--a-vout', required=True, type=int)
    parser.add_argument('--b-vout', required=True, type=int)
    parser.add_argument('--target-state', required=True, nargs=2, type=int, metavar=('X', 'Y'))
    parser.add_argument('--target-amount', required=True, type=int)
    parser.add_argument('--expected-model-sha256', required=True, help='independently approved source-derived Q model digest')
    parser.add_argument('--gforth', default='gforth')
    parser.add_argument('--checker-sha256')
    parser.add_argument('--parent-policy', choices=('relative', 'anchored'), default='relative')
    parser.add_argument('--expected-parent', help='caller-supplied txid; does not establish an independent anchor')
    parser.add_argument('--diagnostic-witness', nargs=2, type=int, metavar=('X', 'Y'),
                        help='test-only override; fresh transaction and preimages')
    args = parser.parse_args(argv)
    try:
        report, code = spend(args.spec, args.funding_raw, args.expected_model_sha256,
                             a_vout=args.a_vout, b_vout=args.b_vout, target_state=args.target_state,
                             target_amount=args.target_amount, gforth=args.gforth,
                             checker_sha256=args.checker_sha256, parent_policy=args.parent_policy,
                             expected_parent=args.expected_parent,
                             diagnostic_witness=args.diagnostic_witness)
    except (PathError, CPNError, SemanticError, CompileError, OSError, ImportError, ValueError,
            TypeError, KeyError, UnicodeError, RuntimeError) as error:
        report, code = {'status': 'error', 'reason': str(error), 'transaction': None}, 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return code
