"""Offline PELS binding experiment for two sibling inputs and one dead-end output.

This fixed profile deliberately has no owner keys and no useful output; its
synthetic parent is not funded. It is not a deployable contract template.
"""
import argparse
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path

from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.differential import is_chain_gang_script_rejection
from fourthgraph.bsv.script import asm, encode_num, number, push
from fourthgraph.bsv.transaction import Input, Output, Transaction, amount, compact, preimage_forkid
from fourthgraph.compiler.lowering import compile_word
from fourthgraph.compiler.source import CompileError, SourceCompiler
from fourthgraph.workflow.path_verify import EngineError, PathError, _array, _json, _object, _read
from fourthgraph.workflow.protocol import (
    BINDING_CODE, CURRENT_OUTPOINT, FLAG, OUTPUTS_HASH, PREVOUTS_HASH,
    begin, check_field, copy_preimage, field, finish, validate_u32,
)

ROLES = ('input_a', 'input_b', 'input_c')
OUTPUT_AMOUNT = 9000
UINT32_LIMIT = 1 << 32


def _uint(value):
    if type(value) is not int or not 0 <= value < UINT32_LIMIT:
        raise PathError('fixture requires unsigned 32-bit values')
    return value


def _pair(value):
    if not isinstance(value, list) or len(value) != 2:
        raise PathError('witness and state require exactly two values')
    return tuple(_uint(x) for x in value)


def _state(values):
    return b''.join(value.to_bytes(8, 'little') for value in values)


def _output(row):
    _object(row, ('amount', 'lock', 'state'))
    value = row['amount']
    if type(value) is not int or not 0 <= value <= 20000:
        raise PathError('fixture output amount must be within 0..20000')
    kind = row['lock']
    if kind not in ('dead-end', 'dead-end-other'):
        raise PathError('unsupported dead-end output kind')
    suffix = b'' if kind == 'dead-end' else asm('OP_NOP')
    return Output(value, asm('OP_0 OP_VERIFY') + suffix + push(_state(_pair(row['state']))))


def _compile_lock(word, role_vout, *, role_count=2):
    if word.takes != ('cell', 'cell') or word.gives != ('cell',) or word.lock is not None:
        raise PathError('fixture requires a plain ( cell cell -- cell ) Forth word')
    local_rule = compile_word(word, 'safe', spend_entry=True).script
    return _compile_predicate_lock(local_rule, role_vout, role_count=role_count)


def _compile_predicate_lock(local_rule, role_vout, *, role_count=2):
    """Wrap an already lowered, source-bound two-input predicate in the fixture lock."""
    if not isinstance(local_rule, bytes) or not local_rule:
        raise PathError('fixture requires a nonempty compiled predicate')
    # The uint32 guard keeps fixed-width state serialization canonical.
    guards = validate_u32() + asm('OP_SWAP') + validate_u32() + asm('OP_SWAP')
    # Reconstruct the ordered sibling pair from the current authenticated outpoint.
    pairs = [pair for pair in combinations(range(role_count), 2) if role_vout in pair]
    ordered = b''
    for first, second in pairs:
        ordered += (copy_preimage() + field(CURRENT_OUTPOINT, 32) + asm('OP_DUP')
                    + push(first.to_bytes(4, 'little')) + asm('OP_CAT OP_SWAP')
                    + push(second.to_bytes(4, 'little')) + asm('OP_CAT OP_CAT OP_HASH256')
                    + copy_preimage() + field(PREVOUTS_HASH, 32) + asm('OP_EQUAL'))
    if len(pairs) > 1:
        ordered += asm('OP_BOOLOR') * (len(pairs) - 1)
    ordered += asm('OP_VERIFY')
    # The only permitted output is an intentionally unspendable script. It is
    # an output commitment test, not a live successor UTXO implementation.
    prefix = amount(OUTPUT_AMOUNT) + compact(19) + asm('OP_0 OP_VERIFY') + bytes([16])
    output_hash = (number(8) + asm('OP_NUM2BIN OP_SWAP') + number(8)
                   + asm('OP_NUM2BIN OP_SWAP OP_CAT') + push(prefix)
                   + asm('OP_SWAP OP_CAT OP_HASH256') + check_field(OUTPUTS_HASH))
    script = (begin((2,)) + guards + asm('OP_2DUP') + local_rule + asm('OP_VERIFY')
              + push(role_vout.to_bytes(4, 'little')) + check_field(CURRENT_OUTPOINT + 32, 4)
              + ordered + output_hash + finish(FLAG))
    return script, local_rule


def _check(source_a, source_b, candidate_path, *, source_c=None,
           parent_policy='relative', compiled_rules=None):
    """Internal replay; compiled_rules must be source-bound by the caller."""
    from fourthgraph.compiler.source import evaluate as evaluate_forth
    if parent_policy not in ('relative', 'anchored'):
        raise PathError('unsupported parent binding policy')
    if compiled_rules is None:
        source_paths = (Path(source_a), Path(source_b)) + ((Path(source_c),) if source_c else ())
        sources = [_read(path, 1024 * 1024) for path in source_paths]
        names = ('rule-a', 'rule-b', 'rule-c')[:len(source_paths)]
        words = []
        for source, path, name in zip(sources, source_paths, names, strict=True):
            frontend = SourceCompiler(source.decode('utf-8'), source_path=path)
            if name not in frontend.words:
                raise PathError(f'{path}: missing {name}')
            words.append(frontend.words[name])
    else:
        if source_c is not None or len(compiled_rules) != 2:
            raise PathError('source-bound predicate profile requires exactly two rules')
        source_paths = tuple(Path(rule['path']) for rule in compiled_rules)
        sources = [_read(path, 1024 * 1024) for path in source_paths]
        if any(sha256(raw).hexdigest() != rule['source_sha256'] for raw, rule in zip(sources, compiled_rules, strict=True)):
            raise PathError('source changed after formula compilation')
        names = tuple(rule['word'] for rule in compiled_rules)
        words = [None, None]
    if compiled_rules is None:
        compiled = [_compile_lock(word, index, role_count=len(words)) for index, word in enumerate(words)]
    else:
        compiled = [_compile_predicate_lock(rule['script'], index, role_count=2)
                    for index, rule in enumerate(compiled_rules)]
    locks = [entry[0] for entry in compiled]
    if parent_policy == 'anchored':
        return {'status': 'compile_rejected', 'parent_policy': 'anchored',
                'diagnostics': [{'code': 'designated_parent_not_enforced', 'stage': 'lowering',
                                 'message': 'this backend checks sibling outpoints relative to the executing parent; it cannot authenticate an independently designated parent txid'},
                                {'code': 'trusted_anchor_not_established', 'stage': 'policy',
                                 'message': 'a caller-provided txid is not evidence of an independently authorized anchor'}],
                'relative_backend': {'status': 'compiled_only_not_an_anchored_artifact',
                                     'locking_script_sha256': [sha256(lock).hexdigest() for lock in locks]},
                'candidate': 'not_read',
                'limitations': ['no ordinary holder authorization', 'successor output is unspendable',
                                'no parent inclusion or UTXO existence proof']}, 2
    try:
        metadata = chain_metadata()
        if metadata.get('commit') != CONTEXT_PIN:
            raise ValueError('engine provenance mismatch')
        from fourthgraph.bsv.chain_gang import validate_at_heights
    except Exception as error:
        raise EngineError('pinned chain-gang engine unavailable') from None
    # Parent inputs refer to arbitrary synthetic hashes; no previous funds exist.
    primary = Transaction((Input(b'\x91' * 32, 0),), tuple(Output(10000, lock) for lock in locks))
    foreign = Transaction((Input(b'\x92' * 32, 0),), tuple(Output(10000, lock) for lock in locks))
    parents_by_name = {'primary': primary, 'foreign': foreign}
    raw = _read(candidate_path, 1024 * 1024)
    candidate = _object(_json(raw), ('schema_version', 'inputs', 'outputs'))
    if type(candidate['schema_version']) is not int or candidate['schema_version'] != 1:
        raise PathError('unsupported candidate version')
    candidate_inputs = _array(candidate['inputs'])
    candidate_outputs = _array(candidate['outputs'])
    if not 1 <= len(candidate_inputs) <= len(words) or not 1 <= len(candidate_outputs) <= 4:
        raise PathError('invalid number of synthetic inputs or outputs')
    inputs, prevouts, witness, records = [], [], [], []
    seen = set()
    for row in candidate_inputs:
        _object(row, ('port', 'parent', 'vout', 'witness'))
        port, parent_name, vout = row['port'], row['parent'], row['vout']
        if port not in ROLES[:len(words)] or port in seen or parent_name not in parents_by_name:
            raise PathError('unknown or duplicate role/parent')
        if type(vout) is not int or vout not in range(len(words)):
            raise PathError('invalid synthetic parent output slot')
        if vout != ROLES.index(port):
            raise PathError('candidate port label does not match its declared role vout')
        seen.add(port)
        parent = parents_by_name[parent_name]
        values = _pair(row['witness'])
        inputs.append(Input(parent.txid_wire(), vout))
        prevouts.append(parent)
        witness.append(values)
        actual_rule = words[vout]
        result = evaluate_forth(actual_rule, *values) if actual_rule is not None else None
        records.append({'port': port, 'vin': len(inputs) - 1, 'parent': parent_name,
                        'executed_forth_word': names[vout] if result is not None else None,
                        'source_forth_word': names[vout], 'forth_passed': bool(result[0]) if result is not None else None,
                        'local_script_sha256': sha256(compiled[vout][1]).hexdigest(),
                        'locking_script_sha256': sha256(locks[vout]).hexdigest()})
    outputs = tuple(_output(row) for row in candidate_outputs)
    if not inputs or not outputs or len(inputs) > len(words) or len(outputs) > 4:
        raise PathError('invalid number of synthetic inputs or outputs')
    if sum(output.value for output in outputs) > 10000 * len(inputs):
        raise PathError('synthetic transaction output amount exceeds its inputs')
    tx = Transaction(tuple(inputs), outputs)
    preimages = []
    for index, values in enumerate(witness):
        preimage = preimage_forkid(tx, index, 10000, BINDING_CODE, FLAG)
        preimages.append(preimage)
        tx = tx.with_script(index, b''.join(push(encode_num(value)) for value in values) + push(preimage))
    # scriptSig is excluded from BIP143; verify final bytes still hash to the supplied preimage.
    if any(preimage_forkid(tx, i, 10000, BINDING_CODE, FLAG) != preimage for i, preimage in enumerate(preimages)):
        raise PathError('preimage changed after transaction assembly')
    unique = {p.txid(): p for p in prevouts}
    try:
        validate_at_heights(tx, tuple(unique.values()), spend_height=4, activation_height=2,
                            utxo_heights=(3,) * len(inputs))
        accepted = True
    except Exception as error:
        if not is_chain_gang_script_rejection(error):
            raise EngineError('chain-gang replay failed') from None
        accepted = False
    for row, preimage in zip(records, preimages, strict=True):
        row.update(preimage_sha256=sha256(preimage).hexdigest(), sighash='FORKID|ALL (0x41)')
    # This informational local reference is not a policy or trust anchor.
    matches_fixture_parent = all(parent.txid_wire() == primary.txid_wire() for parent in prevouts)
    status = 'offline_script_passed' if accepted else 'offline_script_rejected'
    return {'status': status, 'parent_policy': 'relative', 'chain_gang': metadata,
            'chain_gang_script_status': 'passed' if accepted else 'rejected',
            'fixture_reference': {'local_match': matches_fixture_parent,
                                  'scope': 'informational fixture reference, not an approved trust anchor',
                                  'part_of_relative_policy': False, 'on_chain_binding': 'not_established'},
            'roles': records, 'candidate_sha256': sha256(raw).hexdigest(),
            'sources': [{'path': str(path), 'sha256': sha256(source).hexdigest()}
                        for path, source in zip(source_paths, sources, strict=True)],
            'coverage': {'profile': ('two-sibling-inputs-single-dead-end-output' if len(words) == 2
                                      else 'two-of-three-sibling-inputs-single-dead-end-output'),
                         'sighash': 'BIP143 FORKID|ALL (0x41)', 'ordinary_authorization': 'none',
                         'bindings': ['input role vout', 'ordered allowed pair of sibling prevouts',
                                      'shared uint32 witness encoded in output 0', 'exact sole output lock and amount'],
                         'evidence': 'compiled Script plus CHECKSIG preimage binding, replayed offline by chain-gang',
                         'scope': 'offline synthetic parents; target output is unspendable',
                         'not_proven': ['owner authorization', 'chain inclusion', 'parent UTXO existence',
                                        'externally approved parent txid', 'sibling locking script or deployment provenance',
                                        'fee constraint', 'private witness', 'live successor continuation']}}, 0 if accepted else 1


def check(source_a, source_b, candidate_path, *, source_c=None, parent_policy='relative'):
    """Compile the Forth source and replay only internally generated parents."""
    return _check(source_a, source_b, candidate_path, source_c=source_c, parent_policy=parent_policy)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='4thgraph cpn check-bound-fixture', description=__doc__)
    parser.add_argument('source_a', type=Path)
    parser.add_argument('source_b', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--parent-policy', choices=('relative', 'anchored'), default='relative',
                        help='relative same-parent replay, or fail closed if an anchored artifact is requested')
    parser.add_argument('--source-c', type=Path, help='optional third role for the two-of-three sibling experiment')
    args = parser.parse_args(argv)
    try:
        report, code = check(args.source_a, args.source_b, args.candidate,
                             source_c=args.source_c, parent_policy=args.parent_policy)
    except EngineError as error:
        report, code = {'status': 'engine_error', 'reason': str(error)}, 2
    except (PathError, CompileError, OSError, ImportError, ValueError, TypeError, KeyError, UnicodeError, RuntimeError, AssertionError) as error:
        report, code = {'status': 'error', 'reason': str(error)}, 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return code
