"""Compile a narrow Forth CPN assertion diamond using the existing assembler.

The original graph remains the logical source of truth.  A projection of its
formula leaves is compiled once by the existing formula compiler; the same
validated rules are then selected in memory for each Script execution boundary.
No evidence token is exported or authenticated by these local Script artifacts.
"""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from fourthgraph.workflow.forth_cpn import load_forth_graph
from fourthgraph.workflow.formula_constraints import (
    compile_assertion_mapping, compile_typed_model, typed_model_digest,
)
from fourthgraph.workflow.logical_cpn import LogicalCPN, describe_typed_net, validate_typed_net
from fourthgraph.workflow.path_verify import PathError


def _structure(graph):
    """Validate the complete, intentionally restricted conjunction diamond."""
    graph = validate_typed_net(graph)
    places = {p.name: p for p in graph.places}
    variables = {p.name for p in graph.places if p.metadata.get('kind') == 'variable'}
    evidence = {p.name for p in graph.places if p.metadata == {'kind': 'evidence'}}
    if any(p.type != 'cell' for p in graph.places) or variables | evidence != set(places) or variables & evidence:
        raise PathError('diamond places must be cell variables or evidence places')
    if any(p.initial != 0 or p.capacity is not None for p in graph.places):
        raise PathError('diamond places may not declare an initial marking or capacity')
    producers, consumers, by_name = {}, {p: [] for p in evidence}, {}
    leaves, joins = [], []
    for t in graph.transitions:
        by_name[t.name] = t
        if len(t.outputs) != 1 or t.outputs[0].count != 1 or t.outputs[0].place not in evidence:
            raise PathError('every diamond transition must produce exactly one evidence place')
        output = t.outputs[0].place
        if output in producers:
            raise PathError('diamond evidence place has multiple producers')
        producers[output] = t
        if t.metadata == {'kind': 'join', 'accept': 'all'} and t.word is None:
            if len(t.inputs) != 2 or any(a.count != 1 or a.place not in evidence for a in t.inputs):
                raise PathError('diamond join must read exactly two evidence places')
            joins.append(t)
            for a in t.inputs:
                consumers[a.place].append(t.name)
        else:
            if (not t.word or set(t.metadata) != {'party', 'source', 'arguments', 'accept'}
                    or t.metadata['accept'] != 'zero' or not t.inputs
                    or any(a.count != 1 or a.place not in variables for a in t.inputs)):
                raise PathError('diamond formula must read one or more variable places and produce evidence')
            leaves.append(t)
    if set(producers) != evidence:
        raise PathError('every diamond evidence place must have exactly one producer')
    roots = [p for p in evidence if not consumers[p]]
    if len(roots) != 1 or any(len(consumers[p]) != 1 for p in evidence if p not in roots):
        raise PathError('diamond requires one terminal evidence place and no evidence fanout')
    root = roots[0]
    visited, active = set(), set()
    def walk(place):
        if place in active:
            raise PathError('diamond contains an evidence cycle')
        if place in visited:
            raise PathError('diamond evidence cannot be consumed twice')
        active.add(place)
        t = producers[place]
        if t in joins:
            for a in t.inputs:
                walk(a.place)
        active.remove(place)
        visited.add(place)
    walk(root)
    if visited != evidence or len(leaves) != 4 or len(joins) != 3:
        raise PathError('diamond must contain exactly four leaves and three joins, all reachable from the root')
    final = producers[root]
    if final not in joins or any(producers[a.place] not in joins for a in final.inputs):
        raise PathError('diamond root must join two branch joins')
    for arc in final.inputs:
        branch = producers[arc.place]
        if any(producers[a.place] not in leaves for a in branch.inputs):
            raise PathError('each diamond branch must join two formula leaves')
    used = {a.place for t in leaves for a in t.inputs}
    if used != variables:
        raise PathError('diamond has an unconnected variable place')
    return graph, variables, tuple(leaves), tuple(joins), root, producers


def _project(graph, leaves, shares):
    names = {t.name for t in leaves}
    used = {a.place for t in leaves for a in t.inputs}
    projected = LogicalCPN(tuple(p for p in graph.places if p.name in used),
                           tuple(replace(t, outputs=()) for t in graph.transitions if t.name in names))
    filtered = []
    for group in shares:
        members = tuple(endpoint for endpoint in group if endpoint[0] in names)
        if len(members) >= 2:
            filtered.append(members)
    return projected, tuple(filtered)


def _key(row, domains, source_id, boundary):
    # Source, full word, role, ordered place bindings and both declared and
    # formula domains are needed; equal bytes or equal witness values alone
    # say nothing about authority or the identity of an input place.
    return (source_id, boundary, row['source'], row['source_sha256'], row['formula'],
            row['party'], row['formula_script_sha256'], row['predicate_script_sha256'],
            tuple((arg['port'], arg['place'], tuple(domains[arg['place']]),
                   tuple(arg['formula_bounds_inclusive'])) for arg in row['inputs']))


def _compile_boundary(graph, leaves, shares, full_model, domains, source_id, boundary, optimize,
                      allow_input_subsets):
    rows = {r['transition']: r for r in full_model['rules']}
    representatives, chosen, seen = {}, [], {}
    for t in leaves:
        row = rows[t.name]
        key = _key(row, domains, source_id, boundary)
        representative = seen.get(key) if optimize else None
        if representative is None:
            representative = t.name
            seen[key] = representative
            chosen.append(t)
        representatives[t.name] = representative
    reduced_graph, reduced_shares = _project(graph, chosen, shares)
    # Derive the selection from the previously compiled model in memory; do
    # not reopen formula files or silently construct a new predicate.
    reduced_model = deepcopy(full_model)
    reduced_model['graph'] = describe_typed_net(reduced_graph)
    selected = {t.name for t in chosen}
    reduced_model['rules'] = [deepcopy(r) for r in full_model['rules'] if r['transition'] in selected]
    reduced_model['must_share'] = [[{'transition': t, 'port': p} for t, p in group]
                                   for group in reduced_shares]
    reduced_domains = {p.name: domains[p.name] for p in reduced_graph.places}
    mapping = compile_assertion_mapping(reduced_model, reduced_domains, {}, target='script',
                                        typed_graph=reduced_graph, allow_input_subsets=allow_input_subsets)
    nodes = []
    for t in leaves:
        representative = representatives[t.name]
        related = [e for e in mapping['edges'] if e['consumer_transition'] == representative]
        refs = [e.get('artifact_references') for e in related]
        nodes.append({'transition': t.name, 'representative': representative, 'boundary': boundary,
                      'source': rows[t.name]['source'], 'source_sha256': rows[t.name]['source_sha256'],
                      'formula': rows[t.name]['formula'], 'party': rows[t.name]['party'],
                      'inputs': deepcopy(rows[t.name]['inputs']),
                      'predicate_sha256': rows[t.name]['predicate_script_sha256'],
                      'artifact_references': refs if mapping['status'] == 'compiled' else None})
    return {'status': mapping['status'], 'boundary': boundary, 'nodes': nodes,
            'mapping': mapping, 'artifact': mapping['artifact'],
            'diagnostics': mapping.get('diagnostics', [])}


def _edges(graph, nodes=(), transitions=None):
    """Report every original arc; evidence tokens are logical, not materialized."""
    by_node = {node['transition']: node for node in nodes}
    result = []
    for transition in graph.transitions:
        if transitions is not None and transition.name not in transitions:
            continue
        is_join = transition.metadata.get('kind') == 'join'
        for side, arcs in (('input', transition.inputs), ('output', transition.outputs)):
            for index, arc in enumerate(arcs):
                edge = {'transition': transition.name, 'direction': side, 'port': arc.name,
                        'place': arc.place,
                        'mode': 'produce' if side == 'output' else ('consume' if is_join else 'read'),
                        'artifact_references': None,
                        'enforcement': 'logical graph edge; no standalone evidence token is materialized'}
                if not is_join and side == 'input' and transition.name in by_node:
                    node = by_node[transition.name]
                    matching = [i for i, part in enumerate(node['inputs'])
                                if part['port'] == arc.name and part['place'] == arc.place]
                    if len(matching) != 1:
                        raise PathError('diamond logical edge differs from compiled rule binding')
                    if node['artifact_references'] is not None:
                        edge['artifact_references'] = node['artifact_references'][matching[0]]
                        edge['enforcement'] = 'input guard and representative predicate in this Script boundary'
                result.append(edge)
    return result


def compile_forth_diamond(path, *, layout='merged', optimize=True, evidence=None, allow_input_subsets=False):
    """Compile the complete diamond or return independent, unauthenticated parts.

    `evidence` is reserved solely to reject imported evidence: no mechanism to
    authenticate a foreign predicate result or a cross-boundary binding exists.
    """
    if (layout not in ('merged', 'split', 'split-same-script') or type(optimize) is not bool
            or type(allow_input_subsets) is not bool):
        raise PathError('diamond layout must be merged, split or split-same-script; options must be boolean')
    if evidence is not None:
        return {'status': 'unsupported', 'artifact': None, 'parts': [],
                'diagnostics': [{'code': 'external_evidence_unsupported',
                                 'reason': 'no external assertion evidence can be authenticated'}]}
    path = Path(path).resolve(strict=True)
    graph, shares, source_id = load_forth_graph(path)
    graph, _, leaves, joins, root, producers = _structure(graph)
    all_graph, all_shares = _project(graph, leaves, shares)
    model, _, domains, params, warnings, checked_graph, model_digest = compile_typed_model(
        all_graph, all_shares, source_id=source_id, root=path.parent)
    if params:
        raise PathError('diamond parameters are unsupported')
    # Validate every compiled leaf and its original projected input edges
    # before selecting representatives; no invalid leaf may be optimized away.
    compile_assertion_mapping(model, domains, params, target='local', typed_graph=checked_graph)
    graph_view = describe_typed_net(graph)
    identity = typed_model_digest({'source_identity': source_id, 'graph': graph_view,
                                   'formula_projection_sha256': model_digest})
    report = {'layout': layout, 'optimize': optimize, 'allow_input_subsets': allow_input_subsets,
              'source_identity': source_id,
              'graph_identity': identity, 'graph': graph_view, 'root': root,
              'edges': _edges(graph), 'warnings': warnings, 'artifact': None, 'parts': [],
              'scope': 'local compilation identity; no cross-boundary proof, transaction binding or authorization'}
    if layout in ('merged', 'split-same-script'):
        boundary = 'merged' if layout == 'merged' else 'split-same-script'
        part = _compile_boundary(graph, leaves, shares, model, domains, source_id, boundary, optimize,
                                 allow_input_subsets)
        report.update(part)
        report['edges'] = _edges(graph, part['nodes'])
        if layout == 'split-same-script':
            # These are logical branches in the one actual Script, not
            # separately authenticated Script artifacts or evidence tokens.
            report['scope'] = (('one Script execution boundary for both logical branches; '
                                'no independent locks, transaction binding or authorization')
                               if part['status'] == 'compiled' else
                               'requested same-Script execution is unsupported; no Script artifact was emitted')
            report['logical_stages'] = []
            for arc in producers[root].inputs:
                branch = producers[arc.place]
                names = {producers[a.place].name for a in branch.inputs}
                nodes = [node for node in part['nodes'] if node['transition'] in names]
                artifact = part['artifact']
                report['logical_stages'].append({
                    'root': arc.place, 'transition': branch.name, 'boundary': boundary,
                    'status': part['status'], 'nodes': nodes,
                    'edges': _edges(graph, nodes, names | {branch.name}),
                    'artifact_reference': ({'kind': 'same_script', 'sha256': artifact['sha256']}
                                           if artifact is not None else None),
                })
        return report
    for arc in producers[root].inputs:
        branch_root = arc.place
        branch = producers[branch_root]
        names = {producers[a.place].name for a in branch.inputs}
        branch_leaves = tuple(t for t in leaves if t.name in names)
        part = _compile_boundary(graph, branch_leaves, shares, model, domains, source_id,
                                 'split:' + branch_root, optimize, allow_input_subsets)
        part['root'] = branch_root
        part['edges'] = _edges(graph, part['nodes'], names | {branch.name})
        report['parts'].append(part)
    report.update(status='unsupported', nodes=[],
                  diagnostics=[{'code': 'split_binding_unsupported',
                                'reason': 'independent branch Scripts do not authenticate a common input or prove the final join'}])
    return report
