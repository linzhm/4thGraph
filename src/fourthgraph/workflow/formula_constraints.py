"""Compile and evaluate explicitly wired bounded Forth formula constraints.

This local development interface performs no solving, proof, chain execution,
transaction construction, authorization, or privacy-preserving computation.
"""
import argparse
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.bsv.evaluate import evaluate as evaluate_script
from fourthgraph.bsv.script import asm, decode_num, encode_num
from fourthgraph.compiler.script_builder import ScriptBuilder
from fourthgraph.compiler.source import CompileError
from fourthgraph.workflow.logical_cpn import CPNError, parse_net
from fourthgraph.workflow.path_verify import PathError, _array, _json, _name, _object, _read
from fourthgraph.workflow.semantic_cpn import Arc, Marking, Net, Place, Rejected, SemanticError, Token, Transition

SCHEMA = '4thgraph.bound-formulas/1'
OPS = {'int+': lambda a, b: a + b, 'int-': lambda a, b: a - b, 'int*': lambda a, b: a * b}
CELL_MIN, CELL_MAX = -(1 << 63), (1 << 63) - 1


def _digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii')
    return sha256(raw).hexdigest()


def _integer(value):
    if type(value) is not int or not CELL_MIN <= value <= CELL_MAX:
        raise PathError('place values and declared domains must be signed 64-bit integers')
    return value


def _source(root, relative):
    path = Path(_name(relative))
    if path.is_absolute():
        raise PathError('Forth source must be relative to the spec')
    resolved = (root / path).resolve(strict=True)
    if not resolved.is_relative_to(root):
        raise PathError('Forth source leaves the spec directory')
    raw = _read(resolved, 1024 * 1024)
    builder = ScriptBuilder(raw.decode('utf-8'), source_path=resolved)
    return raw, builder


def _ir(formula):
    if len(formula.returns) != 1:
        raise PathError('this profile requires one integer residual per formula')
    rows = []
    for index, step in enumerate(formula.steps):
        if step.operation not in ('input', 'literal', *OPS):
            raise PathError(f'formula operation {step.operation!r} cannot be exported as an exact polynomial')
        if (index < formula.input_count) != (step.operation == 'input'):
            raise PathError('invalid formula input ordering')
        if step.bounds.kind != 'script-int' or step.bounds.bounds is None:
            raise PathError('all formula steps require finite script-int bounds')
        if any(type(arg) is not int or arg < 0 or arg >= index for arg in step.args):
            raise PathError('formula contains an invalid dependency')
        rows.append({'op': step.operation, 'args': list(step.args), 'literal': step.immediate,
                     'bounds_inclusive': list(step.bounds.bounds)})
    return {'input_count': formula.input_count, 'steps': rows, 'returns': list(formula.returns),
            'acceptance': {'operation': 'equals_zero', 'input': formula.returns[0]},
            'arithmetic': 'exact mathematical integers for declared finite bounds'}


def compile_model(spec_path):
    spec_path = Path(spec_path)
    spec_raw = _read(spec_path, 1024 * 1024)
    spec = _object(_json(spec_raw), ('schema_version', 'graph', 'must_share'))
    if type(spec['schema_version']) is not int or spec['schema_version'] != 1:
        raise PathError('unsupported constraint spec version')
    graph = parse_net(spec['graph'])
    places = {place.name: place for place in graph.places}
    params, variables = {}, {}
    for place in graph.places:
        if place.type != 'cell':
            raise PathError('this profile only accepts cell-valued CPN places')
        meta = place.metadata
        if meta.get('kind') == 'parameter':
            _object(meta, ('kind', 'value'))
            params[place.name] = _integer(meta['value'])
        elif meta.get('kind') == 'variable':
            _object(meta, ('kind', 'min', 'max'))
            low, high = _integer(meta['min']), _integer(meta['max'])
            if low > high:
                raise PathError('variable minimum exceeds maximum')
            variables[place.name] = (low, high)
        else:
            raise PathError('each place must declare variable bounds or a fixed parameter')
    root = spec_path.resolve().parent
    builders, rules, runtime, port_map = {}, [], {}, {}
    for transition in graph.transitions:
        if not transition.inputs or transition.outputs or any(a.count != 1 for a in transition.inputs):
            raise PathError('a formula transition must read one or more places and produce no places')
        meta = _object(transition.metadata, ('party', 'source', 'arguments', 'accept'))
        party, source = _name(meta['party']), _name(meta['source'])
        if meta['accept'] != 'zero' or transition.word is None:
            raise PathError('formula transition must declare a word and zero residual acceptance')
        port_to_place = {arc.name: arc.place for arc in transition.inputs}
        arguments = [_name(x) for x in _array(meta['arguments'])]
        if len(arguments) != len(port_to_place) or set(arguments) != set(port_to_place):
            raise PathError('formula argument order must name each connected input port exactly once')
        if source not in builders:
            builders[source] = _source(root, source)
        raw, builder = builders[source]
        word = transition.word.casefold()
        if word not in builder.formula_ir:
            raise PathError(f'{transition.name}: expected a declared formula: word')
        formula = builder.formula_ir[word]
        ir = _ir(formula)
        if len(arguments) != formula.input_count:
            raise PathError(f'{transition.name}: connected port count does not match formula effect')
        bindings = []
        for index, port in enumerate(arguments):
            place = port_to_place[port]
            lo, hi = formula.steps[index].bounds.bounds
            declared = variables[place] if place in variables else (params[place], params[place])
            if not lo <= declared[0] <= declared[1] <= hi:
                raise PathError(f'{transition.name}:{port}: place domain exceeds the Forth input bounds')
            bindings.append({'port': port, 'place': place, 'formula_bounds_inclusive': [lo, hi]})
            port_map[(transition.name, port)] = place
        emitted = builder.emit(word, b'')
        generated, _ = formula.lower()
        if emitted != generated:
            raise PathError('emitted Forth formula differs from the exported formula representation')
        script = emitted + asm('OP_0 OP_NUMEQUAL')
        row = {'transition': transition.name, 'party': party, 'formula': word, 'source': source,
               'source_sha256': sha256(raw).hexdigest(),
               'dependencies': [asdict(item) for item in builder.library_imports],
               'inputs': bindings, 'ir': ir, 'formula_script_sha256': sha256(emitted).hexdigest(),
               'predicate_script_sha256': sha256(script).hexdigest(), 'predicate_script_hex': script.hex()}
        rules.append(row)
        runtime[transition.name] = (formula, emitted, script)
    if set(places) != set(port_map.values()):
        raise PathError('all declared places must be connected to a formula transition')
    for group in _array(spec['must_share']):
        members = _array(group)
        if len(members) < 2:
            raise PathError('must_share requires at least two connected ports')
        endpoints = []
        for member in members:
            _object(member, ('transition', 'port'))
            key = (_name(member['transition']), _name(member['port']))
            if key not in port_map or key in endpoints:
                raise PathError('must_share references a missing or duplicate port')
            endpoints.append(key)
        if len({port_map[key] for key in endpoints}) != 1:
            raise PathError('must_share ports are not connected to the same place')
    by_name = {}
    for (transition, port), place in port_map.items():
        by_name.setdefault(port, []).append({'transition': transition, 'place': place})
    warnings = [{'port': port, 'endpoints': entries, 'reason': 'same port name does not connect distinct places'}
                for port, entries in sorted(by_name.items()) if len({e['place'] for e in entries}) > 1]
    model = {'schema': SCHEMA, 'spec_sha256': sha256(spec_raw).hexdigest(), 'graph': graph.describe(),
             'must_share': spec['must_share'], 'rules': rules,
             'numeric_semantics': 'bounded integer inputs; exact integer add/subtract/multiply; zero residual',
             'domain_enforcement': 'host checked; emitted predicate has no input range guards'}
    return model, runtime, variables, params, warnings


def check(spec_path, candidate_path, receipt_path=None):
    model, runtime, variables, params, warnings = compile_model(spec_path)
    raw = _read(candidate_path, 1024 * 1024)
    candidate = _object(_json(raw), ('values',))
    values = _object(candidate['values'], tuple(variables))
    selected = dict(params)
    for name, (low, high) in variables.items():
        value = _integer(values[name])
        if not low <= value <= high:
            raise PathError(f'{name}: candidate outside declared variable domain [{low}, {high}]')
        selected[name] = value
    model_hash = _digest(model)
    model_rules = {item['transition']: item for item in model['rules']}
    graph = parse_net(model['graph'])
    net = Net(tuple(Place(p.name, 'value', 'cell') for p in graph.places), tuple(
        Transition(t.name, t.word, tuple(Arc(a.name, a.place, 'read') for a in t.inputs), (),
                   _digest(model_rules[t.name])) for t in graph.transitions))
    marking = Marking(tuple(Token(name, name, value) for name, value in selected.items()))
    results = []
    for transition in graph.transitions:
        row = model_rules[transition.name]
        formula, emitted, script = runtime[transition.name]
        args = tuple(selected[item['place']] for item in row['inputs'])
        residual, = formula.inline(args, lambda op, *operands: OPS[op](*operands))
        stack, alt = evaluate_script(emitted, [encode_num(value) for value in args])
        if alt or len(stack) != 1 or decode_num(stack[0]) != residual:
            raise PathError(f'{transition.name}: extracted formula differs from compiled Script execution')
        stack, alt = evaluate_script(script, [encode_num(value) for value in args])
        if alt or len(stack) != 1:
            raise PathError('compiled predicate did not return one flag')
        flag = decode_num(stack[0])
        if (flag != 0) != (residual == 0):
            raise PathError('predicate result differs from extracted residual')
        bindings = {arc.name: arc.place for arc in transition.inputs}
        try:
            net.fire(marking, transition.name, bindings, (), lambda _t, _v: (flag,))
            accepted = True
        except Rejected:
            accepted = False
        results.append({'transition': transition.name, 'party': row['party'],
                        'arguments': [{'port': item['port'], 'place': item['place'], 'value': selected[item['place']]}
                                      for item in row['inputs']],
                        'residual': residual, 'accepted': accepted, 'forth_compiled_script_executed': True})
    evidence = {'schema': '4thgraph.formula-receipt/1', 'model_sha256': model_hash,
                'candidate_sha256': sha256(raw).hexdigest(), 'result_sha256': _digest(results)}
    evidence['identity_sha256'] = _digest(evidence)
    report = {'status': 'accepted' if all(row['accepted'] for row in results) else 'rejected',
              'model_sha256': model_hash, 'model': model, 'results': results, 'evidence': evidence,
              'wiring_warnings': warnings, 'receipt_check': 'not_requested',
              'scope': 'local Forth formula compilation, development Script execution and semantic CPN evaluation',
              'not_proven': ['chain or consensus execution', 'authorization', 'privacy', 'proof or certificate',
                             'completeness or solver correctness', 'Script-level input range enforcement']}
    if receipt_path is not None:
        previous = _json(_read(receipt_path, 1024 * 1024))
        if (not isinstance(previous, dict) or previous.get('evidence') != evidence
                or previous.get('model_sha256') != model_hash or previous.get('model') != model
                or previous.get('results') != results or previous.get('status') != report['status']):
            report['status'] = 'evidence_mismatch'
            report['receipt_check'] = 'mismatch'
            return report, 2
        report['receipt_check'] = 'matched'
    return report, 0 if report['status'] == 'accepted' else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog='4thgraph cpn evaluate-formulas', description=__doc__)
    parser.add_argument('spec', type=Path)
    parser.add_argument('candidate', type=Path, nargs='?')
    parser.add_argument('--describe', action='store_true', help='emit the source-bound formula representation without evaluating a candidate')
    parser.add_argument('--receipt', type=Path, help='re-evaluate and compare the old local receipt identity')
    args = parser.parse_args(argv)
    try:
        if args.describe:
            if args.candidate is not None or args.receipt is not None:
                raise PathError('--describe does not accept a candidate or receipt')
            model, _, _, _, warnings = compile_model(args.spec)
            report, code = {'status': 'compiled', 'model_sha256': _digest(model), 'model': model,
                            'wiring_warnings': warnings, 'candidate': 'not_evaluated',
                            'scope': 'source-bound formula representation; no proof or completeness claim'}, 0
        else:
            if args.candidate is None:
                raise PathError('a candidate is required unless --describe is selected')
            report, code = check(args.spec, args.candidate, args.receipt)
    except (PathError, CPNError, SemanticError, CompileError, OSError, ValueError, TypeError, KeyError, UnicodeError) as error:
        report, code = {'status': 'error', 'reason': str(error)}, 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return code
