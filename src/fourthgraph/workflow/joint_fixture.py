"""Compile and replay a two-party, two-cell offline constraint fixture.

Shared witnesses and output assertions are checked by this host-side fixture;
the independently compiled input locks do not enforce those cross-input claims.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.differential import is_chain_gang_script_rejection
from fourthgraph.bsv.evaluate import ScriptError, evaluate as evaluate_script
from fourthgraph.bsv.script import decode_num, encode_num, push
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.compiler.lowering import compile_word
from fourthgraph.compiler.source import CompileError, SourceCompiler, evaluate
from fourthgraph.workflow.logical_cpn import parse_net
from fourthgraph.workflow.path_verify import PathError, _array, _json, _name, _object, _read


def _integer(value, *, minimum=0, maximum=(1 << 63) - 1):
    if type(value) is not int or not minimum <= value <= maximum:
        raise PathError('integer outside fixture range')
    return value


def _output(row):
    _object(row, ('amount', 'script_hex'))
    amount = _integer(row['amount'], maximum=20000)
    script = row['script_hex']
    if not isinstance(script, str) or not script or len(script) > 20000 or len(script) % 2:
        raise PathError('invalid output Script hex')
    try:
        data = bytes.fromhex(script)
    except ValueError as error:
        raise PathError('invalid output Script hex') from error
    if data.hex() != script:
        raise PathError('output Script hex must be lowercase and contain no whitespace')
    return Output(amount, data)


def check(spec_path, candidate_path, optimization='safe'):
    spec_path, candidate_path = Path(spec_path), Path(candidate_path)
    spec_raw, candidate_raw = _read(spec_path, 1024 * 1024), _read(candidate_path, 1024 * 1024)
    spec = _object(_json(spec_raw), ('schema_version', 'graph', 'witness', 'inputs', 'target'))
    candidate = _object(_json(candidate_raw), ('schema_version', 'inputs', 'outputs'))
    if type(spec['schema_version']) is not int or spec['schema_version'] != 1 or type(candidate['schema_version']) is not int or candidate['schema_version'] != 1:
        raise PathError('unsupported fixture version')
    witness_names = [_name(x) for x in _array(spec['witness'])]
    if len(witness_names) != 2 or len(set(witness_names)) != 2:
        raise PathError('fixture requires two distinct witness names')
    declarations = _array(spec['inputs'])
    if len(declarations) != 2:
        raise PathError('fixture requires exactly two declared input ports')
    compiled = {}
    root = spec_path.parent.resolve()
    for index, item in enumerate(declarations):
        _object(item, ('port', 'source', 'word'))
        port = _name(item['port'])
        if port in compiled:
            raise PathError('duplicate input port')
        source_path = Path(_name(item['source']))
        if source_path.is_absolute():
            raise PathError('source must be relative to spec')
        source_path = (root / source_path).resolve(strict=True)
        if not source_path.is_relative_to(root):
            raise PathError('source escapes spec directory')
        raw = _read(source_path, 1024 * 1024)
        source = SourceCompiler(raw.decode('utf-8'), source_path=source_path)
        word_name = _name(item['word']).casefold()
        if word_name not in source.words:
            raise PathError(f'{port}: missing Forth word')
        word = source.words[word_name]
        if word.takes != ('cell', 'cell') or word.gives != ('cell',) or word.lock is not None:
            raise PathError(f'{port}: fixture requires a plain ( cell cell -- cell ) word')
        code = compile_word(word, optimization, spend_entry=True).script
        # Synthetic parents and inputs only. Their own inputs are not funded or validated.
        parent = Transaction((Input(bytes([index + 1]) * 32, 0),), (Output(10000, code),))
        compiled[port] = {'word': word, 'parent': parent, 'script': code, 'source_sha256': sha256(raw).hexdigest(),
                          'source': item['source'], 'word_name': word_name}
    target = _object(spec['target'], ('port', 'vout', 'amount', 'script_hex'))
    graph = parse_net(spec['graph'])
    if len(graph.transitions) != 1 or len(graph.places) != 3:
        raise PathError('fixture requires one transition and three places')
    transition = graph.transitions[0]
    if (set(a.name for a in transition.inputs) != set(compiled) or len(transition.inputs) != 2
            or len(transition.outputs) != 1 or transition.outputs[0].name != target['port']
            or any(a.count != 1 for a in (*transition.inputs, *transition.outputs))):
        raise PathError('CPN ports do not match the declared inputs and target')
    places = {place.name: place for place in graph.places}
    if (any(place.type != 'utxo' for place in places.values())
            or any(places[a.place].initial != 1 or places[a.place].capacity != 1 for a in transition.inputs)
            or places[transition.outputs[0].place].initial != 0
            or places[transition.outputs[0].place].capacity != 1
            or transition.outputs[0].place in {a.place for a in transition.inputs}):
        raise PathError('fixture requires two initial places and one empty successor place')
    target_vout = _integer(target['vout'], maximum=1000)
    expected_output = _output({'amount': target['amount'], 'script_hex': target['script_hex']})
    outputs = tuple(_output(row) for row in _array(candidate['outputs']))
    if not outputs or len(outputs) > 16:
        raise PathError('fixture requires 1 to 16 outputs')
    inputs, parents, results, claims = [], [], [], []
    seen = set()
    for item in _array(candidate['inputs']):
        _object(item, ('port', 'witness', 'target_vout'))
        port = _name(item['port'])
        if port not in compiled or port in seen:
            raise PathError('unknown or duplicated candidate input port')
        seen.add(port)
        witness = _object(item['witness'], witness_names)
        values = tuple(_integer(witness[name], minimum=-(1 << 63), maximum=(1 << 63) - 1) for name in witness_names)
        claimed_vout = _integer(item['target_vout'], maximum=1000)
        entry = compiled[port]
        forth_result = evaluate(entry['word'], *values)
        if len(forth_result) != 1 or type(forth_result[0]) is not int:
            raise PathError('Forth evaluation did not produce one cell')
        try:
            stack, alt = evaluate_script(entry['script'], list(map(encode_num, values)))
            if len(stack) != 1 or alt:
                raise PathError('compiled Script did not produce a single result')
            script_passed = decode_num(stack[0]) != 0
            script_error = None
        except ScriptError as error:
            script_passed, script_error = False, str(error)
        forth_passed = forth_result[0] != 0
        if script_passed != forth_passed:
            raise PathError(f'{port}: Forth and development Script results differ')
        parent = entry['parent']
        vin = len(inputs)
        inputs.append(Input(parent.txid_wire(), 0, b''.join(push(encode_num(v)) for v in values)))
        parents.append(parent)
        output_matches = claimed_vout == target_vout and claimed_vout < len(outputs) and outputs[claimed_vout] == expected_output
        claims.append({'port': port, 'vin': vin, 'claimed_vout': claimed_vout,
                       'expected_vout': target_vout, 'actual_output_matches': output_matches,
                       'on_chain_binding': 'not_established', 'evidence': 'compiled input Script does not provide a checked output-binding certificate'})
        results.append({'port': port, 'vin': vin, 'parent_outpoint': parent.txid() + ':0',
                        'parent_tx_hex': parent.serialize().hex(), 'witness': dict(witness),
                        'source': entry['source'], 'source_sha256': entry['source_sha256'],
                        'word': entry['word_name'], 'script_sha256': sha256(entry['script']).hexdigest(),
                        'script_hex': entry['script'].hex(), 'forth_result': forth_result[0],
                        'forth_passed': forth_passed, 'development_script_passed': script_passed,
                        'development_script_error': script_error})
    if not inputs:
        raise PathError('candidate must contain at least one actual input')
    if sum(o.value for o in outputs) > 10000 * len(inputs):
        raise PathError('fixture outputs exceed supplied input amounts')
    tx = Transaction(tuple(inputs), outputs)
    for claim in claims:
        vout = claim['claimed_vout']
        actual = outputs[vout] if vout < len(outputs) else None
        claim['actual_outpoint'] = f'{tx.txid()}:{vout}' if actual is not None else None
        claim['actual_amount'] = actual.value if actual is not None else None
        claim['actual_script_hex'] = actual.script.hex() if actual is not None else None
    engine = chain_metadata()
    if engine.get('commit') != CONTEXT_PIN:
        raise PathError('chain-gang does not match the required pin')
    def replay(spend, funding):
        try:
            validate_at_heights(spend, funding, spend_height=4, activation_height=2,
                                utxo_heights=(3,) * len(spend.inputs))
            return True, None
        except ValueError as error:
            if not is_chain_gang_script_rejection(error):
                raise
            return False, str(error)
    chain_passed, chain_reason = replay(tx, tuple(parents))
    for index, row in enumerate(results):
        probe = Transaction((inputs[index],), (Output(9000, b'\x51'),))
        passed, reason = replay(probe, (parents[index],))
        row['chain_gang_standalone'] = {'status': 'passed' if passed else 'rejected', 'reason': reason,
                                        'txid': probe.txid(), 'raw_hex': probe.serialize().hex(),
                                        'scope': 'separate one-input diagnostic transaction'}
    missing = [port for port in compiled if port not in seen]
    claims.extend({'port': port, 'vin': None, 'claimed_vout': None, 'expected_vout': target_vout,
                   'actual_output_matches': False, 'actual_outpoint': None, 'actual_amount': None,
                   'actual_script_hex': None, 'on_chain_binding': 'not_established',
                   'evidence': 'required input absent from actual transaction'} for port in missing)
    rows = candidate['inputs']
    shared = not missing and all(row['witness'] == rows[0]['witness'] for row in rows)
    output_policy = not missing and all(row['actual_output_matches'] for row in claims)
    local = shared and output_policy and chain_passed
    return {'status': 'local_candidate_passed' if local else 'local_candidate_rejected',
            'on_chain_joint_assertion_verified': False,
            'cpn': {'transition': transition.name, 'input_ports': [a.name for a in transition.inputs],
                    'output_port': transition.outputs[0].name, 'all_input_ports_present': not missing,
                    'scope': 'structural model only; edges do not enforce transaction bindings'},
            'spec_sha256': sha256(spec_raw).hexdigest(), 'candidate_sha256': sha256(candidate_raw).hexdigest(),
            'optimization': optimization, 'inputs': results,
            'shared_witness': {'local_match': shared, 'on_chain_binding': 'not_established',
                               'missing_ports': missing},
            'output_binding': {'local_match': output_policy, 'expected_vout': target_vout,
                               'expected_amount': expected_output.value, 'expected_script_hex': expected_output.script.hex(),
                               'ports': claims, 'on_chain_binding': 'not_established'},
            'required_inputs': {'local_match': not missing, 'missing_ports': missing, 'on_chain_binding': 'not_established'},
            'transaction': {'raw_hex': tx.serialize().hex(), 'txid': tx.txid(),
                            'chain_gang': {'status': 'passed' if chain_passed else 'rejected', 'reason': chain_reason,
                                           'engine': engine, 'input_count': len(inputs)},
                            'scope': 'synthetic unfunded parents; input Script replay only'},
            'limitations': ['shared witness, required inputs and output binding are host-side checks only',
                            'no signatures, inclusion, unspentness, provenance, privacy or joint proof verified']}, 0 if local else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog='4thgraph cpn check-joint-fixture', description=__doc__)
    parser.add_argument('spec', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--optimization', choices=('baseline', 'safe', 'stack', 'dataflow'), default='safe')
    args = parser.parse_args(argv)
    try:
        report, code = check(args.spec, args.candidate, args.optimization)
    except (PathError, CompileError, OSError, ImportError, ValueError, TypeError, KeyError, UnicodeError) as error:
        report, code = {'status': 'error', 'reason': str(error), 'on_chain_joint_assertion_verified': False}, 2
    print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True))
    return code
