"""Compile and evaluate explicitly wired bounded Forth formula constraints.

This local development interface performs no solving, proof, chain execution,
transaction construction, authorization, or privacy-preserving computation.
"""
import argparse
from collections import deque
from dataclasses import asdict
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import struct

from fourthgraph.bsv.evaluate import evaluate as evaluate_script
from fourthgraph.bsv.script import asm, decode_num, encode_num, number, script_operations
from fourthgraph.compiler.script_builder import ScriptBuilder
from fourthgraph.compiler.source import CompileError, Tokens
from fourthgraph.compiler.ranges import PORTABLE_SCRIPT_INT, script_num_checks
from fourthgraph.workflow.logical_cpn import CPNError, describe_typed_net, parse_net, validate_typed_net
from fourthgraph.workflow.path_verify import PathError, _array, _json, _name, _object, _read
from fourthgraph.workflow.semantic_cpn import Arc, Marking, Net, Place, Rejected, SemanticError, Token, Transition

SCHEMA = '4thgraph.bound-formulas/1'
OPS = {'int+': lambda a, b: a + b, 'int-': lambda a, b: a - b, 'int*': lambda a, b: a * b}
CELL_MIN, CELL_MAX = -(1 << 63), (1 << 63) - 1


def _digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii')
    return sha256(raw).hexdigest()


def typed_model_digest(value):
    """Hash a typed Forth model by a versioned, domain-separated walk.

    This stream is deliberately distinct from the legacy JSON certificate
    identity. It has no intermediate JSON document and cannot authenticate a
    legacy JSON certificate as the new source instance.
    """
    digest = sha256(b'4thgraph.forth-typed-model/1\0')
    active = set()
    def length(n):
        digest.update(n.to_bytes(8, 'big'))
    def walk(item):
        if item is None:
            digest.update(b'n')
        elif type(item) is bool:
            digest.update(b't' if item else b'f')
        elif type(item) is int:
            data = str(item).encode('ascii')
            digest.update(b'i'); length(len(data)); digest.update(data)
        elif type(item) is float:
            if not math.isfinite(item):
                raise PathError('typed model identity requires finite numbers')
            digest.update(b'd'); digest.update(struct.pack('>d', item))
        elif type(item) is str:
            data = item.encode('utf-8')
            digest.update(b's'); length(len(data)); digest.update(data)
        elif isinstance(item, (list, tuple)):
            identity = id(item)
            if identity in active:
                raise PathError('typed model identity cannot contain cycles')
            active.add(identity)
            try:
                digest.update(b'l'); length(len(item))
                for child in item:
                    walk(child)
            finally:
                active.remove(identity)
        elif isinstance(item, dict):
            if any(not isinstance(key, str) for key in item):
                raise PathError('typed model keys must be strings')
            identity = id(item)
            if identity in active:
                raise PathError('typed model identity cannot contain cycles')
            active.add(identity)
            try:
                digest.update(b'm'); length(len(item))
                for key in sorted(item):
                    walk(key); walk(item[key])
            finally:
                active.remove(identity)
        else:
            raise PathError('unsupported typed model identity value')
    walk(value)
    return digest.hexdigest()


def _integer(value):
    if type(value) is not int or not CELL_MIN <= value <= CELL_MAX:
        raise PathError('place values and declared domains must be signed 64-bit integers')
    return value


def _source(root, relative, *, typed=False):
    path = Path(_name(relative))
    if path.is_absolute():
        raise PathError('Forth source must be relative to the spec')
    resolved = (root / path).resolve(strict=True)
    if not resolved.is_relative_to(root):
        raise PathError('Forth source leaves the spec directory')
    raw = _read(resolved, 1024 * 1024)
    if typed and any(token.name == 'require' for token in Tokens(raw.decode('utf-8'))):
        raise PathError('typed Forth CPN rule REQUIRE is not supported without the JSON-based library identity path')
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
    return _compile_graph_model(graph, spec['must_share'], root=spec_path.resolve().parent,
                                graph_view=graph.describe(),
                                identity={'schema': SCHEMA, 'spec_sha256': sha256(spec_raw).hexdigest()}, typed=False)


def compile_typed_model(graph, must_share, *, source_id, root):
    """Compile a validated in-memory CPN constructed by the Forth frontend.

    This entry does not parse or encode JSON. Its source identity is explicitly
    distinct from the legacy JSON-input schema and must not be substituted for
    an existing JSON model/certificate digest.
    """
    if not isinstance(source_id, str) or not re.fullmatch(r'forth-cpn-source-sha256/1:[0-9a-f]{64}', source_id):
        raise PathError('typed Forth source identity must be a versioned SHA-256')
    graph = validate_typed_net(graph)
    if not isinstance(must_share, tuple):
        raise PathError('typed must_share must be a tuple of endpoint groups')
    groups = []
    for group in must_share:
        if not isinstance(group, tuple):
            raise PathError('typed must_share groups must be tuples')
        members = []
        for endpoint in group:
            if not isinstance(endpoint, tuple) or len(endpoint) != 2:
                raise PathError('typed must_share endpoints must be transition/port pairs')
            members.append({'transition': _name(endpoint[0]), 'port': _name(endpoint[1])})
        groups.append(members)
    result = _compile_graph_model(graph, groups, root=Path(root).resolve(),
                                  graph_view=describe_typed_net(graph),
                                  identity={'schema': '4thgraph.bound-formulas.forth-typed/1',
                                            'source_identity': source_id}, typed=True)
    return (*result, graph, typed_model_digest(result[0]))


def _compile_graph_model(graph, must_share, *, root, graph_view, identity, typed):
    """Shared formula compiler over an already validated LogicalCPN."""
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
            builders[source] = _source(root, source, typed=typed)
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
    for group in _array(must_share):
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
    model = {**identity, 'graph': graph_view,
             'must_share': must_share, 'rules': rules,
             'numeric_semantics': 'bounded integer inputs; exact integer add/subtract/multiply; zero residual',
             'domain_enforcement': 'host checked; emitted predicate has no input range guards'}
    return model, runtime, variables, params, warnings


def compile_assertion_mapping(model, variables, params, *, target='local', typed_graph=None,
                              allow_input_subsets=False):
    """Compile an assertion mapping, rechecking mutable caller-owned models."""
    return _compile_assertion_mapping(model, variables, params, target=target, typed_graph=typed_graph,
                                      allow_input_subsets=allow_input_subsets)


def compile_typed_assertions(graph, must_share, *, source_id, root, target='script', allow_input_subsets=False):
    """Build a fresh typed model and assertion mapping as one operation.

    The just-built model has not escaped to the caller, so its single identity
    walk may be reused by the mapping. The public mapping/check entry points
    rehash caller-owned mutable models to detect subsequent modification.
    """
    compiled = compile_typed_model(graph, must_share, source_id=source_id, root=root)
    model, _, variables, params, _, frozen_graph, model_digest = compiled
    mapping = _compile_assertion_mapping(model, variables, params, target=target,
                                         typed_graph=frozen_graph, _verified_native_digest=model_digest,
                                         allow_input_subsets=allow_input_subsets)
    return compiled, mapping


def _compile_subset_script(result, variables, rules):
    """Assemble selected predicate arguments from one immutable input stack.

    This is an opt-in generalization of the existing same-pair Script target.
    Every guard and predicate consumes a copy, so all checks see exactly the
    same original Script values within this execution boundary.
    """
    order = list(variables)
    positions = {place: index for index, place in enumerate(order)}
    count = len(order)
    script, segments = bytearray(), []

    def append(kind, code, **metadata):
        start = len(script)
        script.extend(code)
        segments.append({'kind': kind, 'start': start, 'end_exclusive': len(script), **metadata})

    for place in order:
        depth = count - 1 - positions[place]
        code = number(depth) + asm('OP_PICK') + script_num_checks(variables[place]) + asm('OP_DROP')
        append('input_guard', code, place=place, stack_depth_from_top=depth,
               checks=['canonical ScriptNum', 'declared inclusive range'])
    for index, rule in enumerate(rules):
        for arg_index, arg in enumerate(rule['inputs']):
            place = arg['place']
            depth = count - 1 - positions[place] + arg_index
            append('shared_input_copy', number(depth) + asm('OP_PICK'),
                   transition=rule['transition'], place=place, argument_index=arg_index,
                   stack_depth_from_top=depth)
        append('predicate', bytes.fromhex(rule['predicate_script_hex']), transition=rule['transition'],
               predicate_sha256=rule['predicate_script_sha256'], static_occurrences=1,
               runtime='at most once; earlier rejection short-circuits')
        if index + 1 < len(rules):
            append('and_verify', asm('OP_VERIFY'), transition=rule['transition'])
    # Each predicate consumed only copied arguments. Preserve the last Boolean
    # temporarily while removing exactly the original N inputs, leaving any
    # earlier caller stack prefix and altstack prefix unchanged.
    cleanup = asm('OP_TOALTSTACK') + asm('OP_2DROP') * (count // 2)
    if count % 2:
        cleanup += asm('OP_DROP')
    append('input_cleanup', cleanup + asm('OP_FROMALTSTACK'))

    def reference(segment):
        return {'start': segment['start'], 'end_exclusive': segment['end_exclusive']}

    for edge in result['edges']:
        place, transition, arg_index = edge['source_place'], edge['consumer_transition'], edge['argument_index']
        edge['enforcement'] = 'ordered input place copied from the original shared Script stack with OP_PICK'
        guard = next(s for s in segments if s['kind'] == 'input_guard' and s['place'] == place)
        predicate = next(s for s in segments if s['kind'] == 'predicate' and s['transition'] == transition)
        copying = next(s for s in segments if s['kind'] == 'shared_input_copy'
                       and s['transition'] == transition and s['argument_index'] == arg_index)
        edge['artifact_references'] = {'input_guard': reference(guard), 'predicate': reference(predicate),
                                       'shared_input_copy': reference(copying),
                                       'input_mode': 'picked from original shared stack',
                                       'stack_depth_from_top': count - 1 - positions[place],
                                       'copy_depth_from_top': copying['stack_depth_from_top']}
    for shared in result['shared_values']:
        shared['enforcement'] = 'all consumers copy the same original place value with OP_PICK'
    result['conjunction']['artifact_references'] = {
        'and_verify': [{'transition': s['transition'], **reference(s)}
                       for s in segments if s['kind'] == 'and_verify'],
        'final_predicate': reference(next(s for s in segments
                                          if s['kind'] == 'predicate' and s['transition'] == rules[-1]['transition']))}
    result['artifact'] = {'kind': 'single_input_locking_script', 'script_hex': script.hex(),
                          'sha256': sha256(script).hexdigest(), 'bytes': len(script), 'segments': segments,
                          'initial_stack_bottom_to_top': ['...stack_prefix', *order],
                          'final_stack': 'unchanged stack prefix followed by one Boolean acceptance flag',
                          'clean_stack_assumption': False,
                          'not_enforced': ['transaction or cross-input binding', 'holder authorization',
                                           'semantic claims beyond the compiled predicates']}
    result['scope'] = ('single-input Script over bounded integer places; predicates share copied values '
                       'within one execution; no transaction or cross-input binding or authorization')
    return result


def _compile_assertion_mapping(model, variables, params, *, target='local', typed_graph=None,
                               _verified_native_digest=None, allow_input_subsets=False):
    """Map actual formula arcs to their local or single-Script enforcement.

    The source-bound model is not modified: its historical digest remains the
    identity of the Forth and CPN instance. The returned mapping is derived
    from that model and the same predicate bytes used for candidate checks.
    Callers must supply a model obtained from trusted local compile_model;
    a self-declared model and digest alone do not authenticate a source file.
    The default Script target requires two shared variables in the same order.
    The opt-in subset mode accepts one to 64 bounded variable places and
    copies each predicate's ordered inputs from a common Script stack. Neither
    mode authenticates transaction or cross-input bindings.
    """
    if type(allow_input_subsets) is not bool:
        raise PathError('allow_input_subsets must be boolean')
    if target not in ('local', 'script', 'chain'):
        raise PathError('assertion target must be local, script, or chain')
    # Do not accept a range or value dictionary that describes a different
    # graph from the source model whose identity is reported below.
    if typed_graph is None:
        if model.get('schema') == '4thgraph.bound-formulas.forth-typed/1':
            raise PathError('typed Forth model requires its typed graph; no JSON fallback')
        graph = parse_net(model['graph'])
        model_digest = _digest(model)
    else:
        if model.get('schema') != '4thgraph.bound-formulas.forth-typed/1':
            raise PathError('typed graph requires the Forth typed model schema')
        graph = validate_typed_net(typed_graph)
        if describe_typed_net(graph) != model['graph']:
            raise PathError('typed graph differs from the compiled Forth source model')
        model_digest = (_verified_native_digest if _verified_native_digest is not None
                        else typed_model_digest(model))
    declared_variables, declared_params = {}, {}
    for place in graph.places:
        metadata = place.metadata
        if place.type != 'cell':
            raise PathError('assertion mapping requires cell-valued places')
        if metadata.get('kind') == 'variable':
            _object(metadata, ('kind', 'min', 'max'))
            low, high = _integer(metadata['min']), _integer(metadata['max'])
            if low > high:
                raise PathError('variable minimum exceeds maximum')
            declared_variables[place.name] = (low, high)
        elif metadata.get('kind') == 'parameter':
            _object(metadata, ('kind', 'value'))
            declared_params[place.name] = _integer(metadata['value'])
        else:
            raise PathError('assertion mapping requires declared variables or parameters')
    if (not isinstance(variables, dict)
            or any(not isinstance(bounds, tuple) or len(bounds) != 2
                   or any(type(value) is not int for value in bounds) for bounds in variables.values())
            or list(variables.items()) != list(declared_variables.items())
            or not isinstance(params, dict) or any(type(value) is not int for value in params.values())
            or list(params.items()) != list(declared_params.items())):
        raise PathError('assertion inputs or bounds differ from the source model graph')
    rules = model['rules']
    if not rules:
        raise PathError('assertion compilation requires at least one formula rule')
    if [rule['transition'] for rule in rules] != [transition.name for transition in graph.transitions]:
        raise PathError('assertion rule order differs from the source model graph')
    for transition, rule in zip(graph.transitions, rules, strict=True):
        ports = {arc.name: arc.place for arc in transition.inputs}
        arguments = transition.metadata.get('arguments')
        if (transition.outputs or any(arc.count != 1 for arc in transition.inputs)
                or not isinstance(arguments, list) or len(arguments) != len(ports)
                or set(arguments) != set(ports)
                or [(part['port'], part['place']) for part in rule['inputs']]
                != [(port, ports[port]) for port in arguments]
                or not isinstance(transition.word, str) or rule['formula'] != transition.word.casefold()
                or rule['party'] != transition.metadata.get('party')
                or rule['source'] != transition.metadata.get('source')
                or transition.metadata.get('accept') != 'zero'):
            raise PathError('assertion rule bindings differ from the source model graph')
        try:
            predicate = bytes.fromhex(rule['predicate_script_hex'])
        except (TypeError, ValueError) as error:
            raise PathError('invalid compiled assertion predicate bytes') from error
        if (predicate.hex() != rule['predicate_script_hex']
                or sha256(predicate).hexdigest() != rule['predicate_script_sha256']):
            raise PathError('compiled assertion predicate digest differs from its bytes')
    actual_ports = {(transition.name, arc.name): arc.place
                    for transition in graph.transitions for arc in transition.inputs}
    for group in _array(model['must_share']):
        members = _array(group)
        if len(members) < 2:
            raise PathError('must_share requires at least two connected ports')
        endpoints = []
        for member in members:
            _object(member, ('transition', 'port'))
            endpoint = (_name(member['transition']), _name(member['port']))
            if endpoint not in actual_ports or endpoint in endpoints:
                raise PathError('must_share references a missing or duplicate port')
            endpoints.append(endpoint)
        if len({actual_ports[endpoint] for endpoint in endpoints}) != 1:
            raise PathError('must_share ports are not connected to the same place')
    variable_order = list(variables)
    edges = []
    predicates = []
    consumers = {}
    for rule in rules:
        transition = rule['transition']
        arguments = []
        for index, argument in enumerate(rule['inputs']):
            place, port = argument['place'], argument['port']
            if place not in variables and place not in params:
                raise PathError('compiled assertion refers to an unknown place')
            entry = {'source_place': place, 'consumer_transition': transition,
                     'consumer_port': port, 'argument_index': index,
                     'semantic': 'read the value of this place',
                     'enforcement': ('one selected host marking value' if target == 'local'
                                     else 'same top-of-stack input item copied into each predicate')}
            edges.append(entry)
            arguments.append({'port': port, 'place': place, 'argument_index': index})
            consumers.setdefault(place, []).append({'transition': transition, 'port': port, 'argument_index': index})
        predicates.append({'transition': transition, 'party': rule['party'], 'formula': rule['formula'],
                           'source_sha256': rule['source_sha256'], 'arguments': arguments,
                           'predicate_sha256': rule['predicate_script_sha256'],
                           'predicate_hex': rule['predicate_script_hex'], 'accept': 'residual equals zero'})
    shared = [{'source_place': place, 'consumers': endpoints,
               'semantic': 'all consumers read the same place value',
               'enforcement': ('one selected host marking value' if target == 'local'
                               else 'one shared input stack item, duplicated for predicates')}
              for place, endpoints in consumers.items() if len(endpoints) > 1]
    result = {'schema': '4thgraph.formula-assertion-mapping/1', 'status': 'compiled',
              'target': target, 'source_model_sha256': model_digest,
              'provenance': 'mapping is derived from a locally compiled model; a caller-supplied model and hash do not authenticate source',
              'input_place_order': variable_order, 'edges': edges, 'shared_values': shared,
              'predicates': predicates,
              'conjunction': {'semantic': 'every predicate must accept',
                              'enforcement': ('host combines acceptance flags with all'
                                              if target == 'local' else 'OP_VERIFY and final predicate flag')},
              'artifact': None,
              'scope': {'local': 'local semantic marking and development Script evaluator',
                        'script': 'single-input Script over bounded integer places; no C/R domain claim, real-domain imaginary-zero check, transaction or cross-input binding, authorization, or completeness proof',
                        'chain': 'requested transaction-level enforcement'}[target]}
    if typed_graph is not None:
        result['source_model_identity_scheme'] = '4thgraph.forth-typed-model/1'
    if target == 'local':
        return result

    old_pair = len(variable_order) == 2 and all(
        [part['place'] for part in rule['inputs']] == variable_order for rule in rules)
    reasons = []
    if target == 'chain':
        reasons.append('transaction-level or cross-input assertion binding is not implemented for this profile')
    if allow_input_subsets:
        if not 1 <= len(variable_order) <= 64 or params:
            reasons.append('script target requires between one and 64 variable places and no parameters')
        if any(not rule['inputs'] or any(part['place'] not in variables for part in rule['inputs'])
               for rule in rules):
            reasons.append('every predicate must consume one or more declared variable places')
    else:
        if len(variable_order) != 2 or params:
            reasons.append('script target requires exactly two variable places and no parameters')
        if any([part['place'] for part in rule['inputs']] != variable_order for rule in rules):
            reasons.append('every predicate must consume the same two places in the same order')
    if any(low < -PORTABLE_SCRIPT_INT or high >= PORTABLE_SCRIPT_INT for low, high in variables.values()):
        reasons.append('script target requires bounded portable ScriptNum input ranges')
    if allow_input_subsets and not old_pair:
        for rule in rules:
            try:
                steps = rule['ir']['steps']
                if not isinstance(steps, list) or not steps:
                    raise ValueError
                bounds = [step['bounds_inclusive'] for step in steps]
                if any(not isinstance(pair, list) or len(pair) != 2
                       or any(type(value) is not int for value in pair) or pair[0] > pair[1]
                       for pair in bounds):
                    raise ValueError
            except (KeyError, TypeError, ValueError) as error:
                raise PathError('formula intermediate bounds must be finite inclusive integers') from error
            if any(low < -PORTABLE_SCRIPT_INT or high >= PORTABLE_SCRIPT_INT for low, high in bounds):
                reasons.append('formula intermediate bounds exceed portable ScriptNum range')
                break
    if reasons:
        for edge in result['edges']:
            edge['enforcement'] = f'not emitted: unsupported {target} target'
        for group in result['shared_values']:
            group['enforcement'] = f'not emitted: unsupported {target} target'
        result['conjunction']['enforcement'] = f'not emitted: unsupported {target} target'
        result.update(status='unsupported', artifact=None,
                      diagnostics=[{'code': 'assertion_target_unsupported', 'reason': reason} for reason in reasons],
                      scope=f'requested {target} target could not be compiled; no local fallback was performed')
        return result

    # Preserve the original, byte-for-byte stable two-input assembly when all
    # predicates use the whole input pair in order. Other layouts are opt-in:
    # their predicates copy their own ordered subsets from the same stack.
    if not old_pair:
        return _compile_subset_script(result, variables, rules)

    script = bytearray()
    segments = []
    def append(kind, code, **metadata):
        start = len(script)
        script.extend(code)
        segments.append({'kind': kind, 'start': start, 'end_exclusive': len(script), **metadata})

    # Guard the top (second place), then swap to guard the first, and restore.
    # A pre-existing stack prefix is intentionally left intact.
    append('input_guard', script_num_checks(variables[variable_order[1]]), place=variable_order[1],
           checks=['canonical ScriptNum', 'declared inclusive range'])
    append('stack_swap', asm('OP_SWAP'))
    append('input_guard', script_num_checks(variables[variable_order[0]]), place=variable_order[0],
           checks=['canonical ScriptNum', 'declared inclusive range'])
    append('stack_swap', asm('OP_SWAP'))
    for index, rule in enumerate(rules):
        if index + 1 < len(rules):
            append('shared_input_copy', asm('OP_2DUP'), transition=rule['transition'])
        append('predicate', bytes.fromhex(rule['predicate_script_hex']), transition=rule['transition'],
               predicate_sha256=rule['predicate_script_sha256'], static_occurrences=1,
               runtime='at most once; earlier rejection short-circuits')
        if index + 1 < len(rules):
            append('and_verify', asm('OP_VERIFY'), transition=rule['transition'])
    def reference(segment):
        return {'start': segment['start'], 'end_exclusive': segment['end_exclusive']}

    for edge in result['edges']:
        place, transition = edge['source_place'], edge['consumer_transition']
        guard = next(segment for segment in segments if segment['kind'] == 'input_guard' and segment['place'] == place)
        predicate = next(segment for segment in segments if segment['kind'] == 'predicate' and segment['transition'] == transition)
        copying = next((segment for segment in segments if segment['kind'] == 'shared_input_copy'
                        and segment['transition'] == transition), None)
        edge['artifact_references'] = {'input_guard': reference(guard), 'predicate': reference(predicate),
                                       'shared_input_copy': reference(copying) if copying else None,
                                       'input_mode': 'duplicated pair' if copying else 'original pair',
                                       'stack_depth_from_top': 1 - edge['argument_index']}
    result['conjunction']['artifact_references'] = {
        'and_verify': [{'transition': segment['transition'], **reference(segment)}
                       for segment in segments if segment['kind'] == 'and_verify'],
        'final_predicate': reference(next(segment for segment in segments
                                          if segment['kind'] == 'predicate' and segment['transition'] == rules[-1]['transition']))}
    result['artifact'] = {'kind': 'single_input_locking_script', 'script_hex': script.hex(),
                          'sha256': sha256(script).hexdigest(), 'bytes': len(script), 'segments': segments,
                          'initial_stack_bottom_to_top': ['...stack_prefix', *variable_order],
                          'final_stack': 'unchanged stack prefix followed by one Boolean acceptance flag',
                          'clean_stack_assumption': False,
                          'not_enforced': ['transaction or cross-input binding', 'holder authorization',
                                           'real-domain imaginary-zero condition', 'C/R completeness']}
    return result


def _evaluate_compiled(model, runtime, variables, params, values, *, graph, assertion_mapping,
                       digest_rule, check_runtime=False):
    """Evaluate the already compiled typed graph and one in-memory marking."""
    mapped_predicates = {entry['transition']: entry for entry in assertion_mapping['predicates']}
    values = _object(values, tuple(variables))
    selected = dict(params)
    for name, (low, high) in variables.items():
        value = _integer(values[name])
        if not low <= value <= high:
            raise PathError(f'{name}: candidate outside declared variable domain [{low}, {high}]')
        selected[name] = value
    model_rules = {item['transition']: item for item in model['rules']}
    net = Net(tuple(Place(p.name, 'value', 'cell') for p in graph.places), tuple(
        Transition(t.name, t.word, tuple(Arc(a.name, a.place, 'read') for a in t.inputs), (),
                   digest_rule(model_rules[t.name])) for t in graph.transitions))
    marking = Marking(tuple(Token(name, name, value) for name, value in selected.items()))
    results = []
    for transition in graph.transitions:
        row = model_rules[transition.name]
        formula, emitted, script = runtime[transition.name]
        if check_runtime and (sha256(emitted).hexdigest() != row['formula_script_sha256']
                              or script.hex() != row['predicate_script_hex']):
            raise PathError('typed runtime predicate differs from its source-bound model')
        # Use the compiled place-to-port mapping for the actual local read.
        # A shared place therefore supplies one selected value to every edge.
        mapped = mapped_predicates[transition.name]
        args = tuple(selected[item['place']] for item in mapped['arguments'])
        residual, = formula.inline(args, lambda op, *operands: OPS[op](*operands))
        # Execute the predicate once. The evaluator observes stacks before
        # each instruction and once after the final instruction; retaining the
        # last three snapshots captures the residual immediately before the
        # fixed OP_0 OP_NUMEQUAL suffix, then its input and output stacks.
        # Count instructions without executing them so only those three
        # observations copy stack data, even for large intermediate stacks.
        if script != emitted + asm('OP_0 OP_NUMEQUAL'):
            raise PathError('compiled predicate does not have the expected zero-comparison suffix')
        instruction_count = 0
        last_instructions = deque(maxlen=2)
        for instruction in script_operations(script):
            instruction_count += 1
            last_instructions.append(instruction)
        if tuple(last_instructions) != (asm('OP_0'), asm('OP_NUMEQUAL')):
            raise PathError('compiled predicate zero-comparison suffix is not on instruction boundaries')
        expected_observations = instruction_count + 1
        observation_count = 0
        snapshots = []
        def observe(stack_now, alt_now):
            nonlocal observation_count
            observation_count += 1
            if expected_observations - 3 < observation_count <= expected_observations:
                snapshots.append((tuple(stack_now), tuple(alt_now)))
        stack, alt = evaluate_script(script, [encode_num(value) for value in args], observe_stack=observe)
        if observation_count != expected_observations or len(snapshots) != 3:
            raise PathError('compiled predicate did not expose its zero-comparison states')
        before_zero, before_equal, final_state = snapshots
        if (before_zero[1] or len(before_zero[0]) != 1
                or decode_num(before_zero[0][0]) != residual):
            raise PathError(f'{transition.name}: extracted formula differs from compiled Script execution')
        if (before_equal != (before_zero[0] + (b'',), ())
                or final_state != (tuple(stack), tuple(alt))):
            raise PathError('compiled predicate zero-comparison states do not match its suffix')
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
    return results


def check_typed_model(compiled, values):
    """Check an in-memory marking against a source-bound typed Forth model.

    No JSON candidate, receipt, or certificate is read or constructed.
    A typed model and its source-bound identity must come from
    ``compile_typed_model``; runtime code and the graph are rechecked.
    """
    if not isinstance(compiled, tuple) or len(compiled) != 7:
        raise PathError('expected a compiled typed Forth model')
    model, runtime, variables, params, warnings, graph, model_hash = compiled
    if typed_model_digest(model) != model_hash:
        raise PathError('typed model changed after compilation')
    mapping = _compile_assertion_mapping(model, variables, params, target='local', typed_graph=graph,
                                         _verified_native_digest=model_hash)
    if mapping['source_model_sha256'] != model_hash:
        raise PathError('typed assertion mapping identity changed')
    results = _evaluate_compiled(model, runtime, variables, params, values, graph=graph,
                                 assertion_mapping=mapping, digest_rule=typed_model_digest,
                                 check_runtime=True)
    status = 'accepted' if all(row['accepted'] for row in results) else 'rejected'
    return {'status': status, 'model_sha256': model_hash,
            'model_identity_scheme': '4thgraph.forth-typed-model/1',
            'results': results, 'assertion_mapping': mapping, 'wiring_warnings': warnings,
            'scope': 'typed local marking and development Script evaluation; no JSON receipt or certificate'}, 0 if status == 'accepted' else 1


def check(spec_path, candidate_path, receipt_path=None):
    model, runtime, variables, params, warnings = compile_model(spec_path)
    assertion_mapping = compile_assertion_mapping(model, variables, params, target='local')
    raw = _read(candidate_path, 1024 * 1024)
    candidate = _object(_json(raw), ('values',))
    values = _object(candidate['values'], tuple(variables))
    model_hash = _digest(model)
    graph = parse_net(model['graph'])
    results = _evaluate_compiled(model, runtime, variables, params, values, graph=graph,
                                 assertion_mapping=assertion_mapping, digest_rule=_digest)
    evidence = {'schema': '4thgraph.formula-receipt/1', 'model_sha256': model_hash,
                'candidate_sha256': sha256(raw).hexdigest(), 'result_sha256': _digest(results)}
    evidence['identity_sha256'] = _digest(evidence)
    report = {'status': 'accepted' if all(row['accepted'] for row in results) else 'rejected',
              'model_sha256': model_hash, 'model': model, 'results': results, 'evidence': evidence,
              'assertion_mapping': assertion_mapping,
              'wiring_warnings': warnings, 'receipt_check': 'not_requested',
              'scope': 'local Forth formula compilation, development Script execution and semantic CPN evaluation',
              'not_proven': ['chain or consensus execution', 'authorization', 'privacy', 'proof or certificate',
                             'completeness or solver correctness', 'Script-level input range enforcement']}
    if receipt_path is not None:
        previous = _json(_read(receipt_path, 1024 * 1024))
        if (not isinstance(previous, dict) or previous.get('evidence') != evidence
                or previous.get('model_sha256') != model_hash or previous.get('model') != model
                or previous.get('results') != results or previous.get('status') != report['status']
                or ('assertion_mapping' in previous and previous['assertion_mapping'] != assertion_mapping)):
            report['status'] = 'evidence_mismatch'
            report['receipt_check'] = 'mismatch'
            return report, 2
        report['receipt_check'] = 'matched'
        report['mapping_receipt_check'] = 'matched' if 'assertion_mapping' in previous else 'not_present'
    return report, 0 if report['status'] == 'accepted' else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog='4thgraph cpn evaluate-formulas', description=__doc__)
    parser.add_argument('spec', type=Path)
    parser.add_argument('candidate', type=Path, nargs='?')
    parser.add_argument('--describe', action='store_true', help='emit the source-bound formula representation without evaluating a candidate')
    parser.add_argument('--compile-assertions', action='store_true', help='compile the CPN edge-to-assertion mapping without evaluating a candidate')
    parser.add_argument('--target', choices=('local', 'script', 'chain'), default='local',
                        help='assertion compilation target; script is one bounded two-place locking Script')
    parser.add_argument('--receipt', type=Path, help='re-evaluate and compare the old local receipt identity')
    args = parser.parse_args(argv)
    try:
        if args.compile_assertions:
            if args.candidate is not None or args.receipt is not None or args.describe:
                raise PathError('--compile-assertions does not accept a candidate, receipt or --describe')
            model, _, variables, params, warnings = compile_model(args.spec)
            mapping = compile_assertion_mapping(model, variables, params, target=args.target)
            report = {'status': mapping['status'], 'model_sha256': _digest(model),
                      'assertion_mapping': mapping, 'wiring_warnings': warnings,
                      'candidate': 'not_evaluated'}
            code = 0 if mapping['status'] == 'compiled' else 2
        elif args.target != 'local':
            raise PathError('--target script or chain requires --compile-assertions; no local fallback is performed')
        elif args.describe:
            if args.candidate is not None or args.receipt is not None:
                raise PathError('--describe does not accept a candidate or receipt')
            model, _, variables, params, warnings = compile_model(args.spec)
            report, code = {'status': 'compiled', 'model_sha256': _digest(model), 'model': model,
                            'assertion_mapping': compile_assertion_mapping(model, variables, params),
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
