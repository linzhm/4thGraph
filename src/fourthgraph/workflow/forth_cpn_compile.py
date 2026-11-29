"""Compile a bounded Forth CPN directly through the existing typed IR.

The graph source is evaluated by the existing 4thGraph Forth frontend; no
JSON document or alternate graph parser is involved in this entry point.
The Forth identity is intentionally distinct from the legacy JSON identity.
"""
import argparse
from pathlib import Path

from fourthgraph.workflow.forth_cpn import load_forth_graph
from fourthgraph.workflow.formula_constraints import compile_typed_assertions
from fourthgraph.workflow.path_verify import PathError


def compile_forth_cpn(path, *, target='script', allow_input_subsets=False):
    """Return the existing typed compilation tuple and its assertion mapping."""
    path = Path(path).resolve(strict=True)
    graph, shares, source_id = load_forth_graph(path)
    return compile_typed_assertions(graph, shares, source_id=source_id, root=path.parent, target=target,
                                    allow_input_subsets=allow_input_subsets)


def _range(reference):
    if reference is None:
        return 'direct'
    return f"{reference['start']}:{reference['end_exclusive']}"


def main(argv=None):
    parser = argparse.ArgumentParser(prog='4thgraph cpn compile-forth-cpn', description=__doc__)
    parser.add_argument('source', type=Path, help='Forth CPN constructor source')
    parser.add_argument('--target', choices=('local', 'script', 'chain'), default='script')
    parser.add_argument('--output', type=Path, help='write compiled Script bytes for a successful script target')
    parser.add_argument('--allow-input-subsets', action='store_true',
                        help='opt in to bounded variable-place subsets in the single-input Script target')
    args = parser.parse_args(argv)
    try:
        if args.output is not None and args.target != 'script':
            raise PathError('--output requires the script target')
        if args.allow_input_subsets and args.target != 'script':
            raise PathError('--allow-input-subsets requires the script target')
        compiled, mapping = compile_forth_cpn(args.source, target=args.target,
                                              allow_input_subsets=args.allow_input_subsets)
        model, _, _, _, warnings, graph, digest = compiled
        if mapping['status'] == 'compiled' and mapping['artifact'] is not None and args.output is not None:
            # Publish the artifact before reporting success. Never replace an
            # existing file (including a symlink).
            with args.output.open('xb') as output:
                output.write(bytes.fromhex(mapping['artifact']['script_hex']))
        print(f"status: {mapping['status']}")
        print(f"target: {args.target}")
        print(f"source_identity: {model['source_identity']}")
        print(f"model_identity_scheme: {mapping['source_model_identity_scheme']}")
        print(f'model_sha256: {digest}')
        print(f'graph: {len(graph.places)} places, {len(graph.transitions)} transitions')
        for warning in warnings:
            print(f"wiring_warning: {warning['reason']} ({warning['port']})")
        if mapping['status'] != 'compiled':
            for item in mapping.get('diagnostics', ()):
                print(f"diagnostic: {item['code']}: {item['reason']}")
            return 2
        artifact = mapping['artifact']
        if artifact is not None:
            script = bytes.fromhex(artifact['script_hex'])
            print(f"input_place_order: {' '.join(mapping['input_place_order'])}")
            print(f"script_bytes: {artifact['bytes']}")
            print(f"script_sha256: {artifact['sha256']}")
            print(f"script_hex: {artifact['script_hex']}")
            for edge in mapping['edges']:
                ref = edge['artifact_references']
                print(f"edge: {edge['source_place']} -> {edge['consumer_transition']}.{edge['consumer_port']} "
                      f"guard={_range(ref['input_guard'])} copy={_range(ref['shared_input_copy'])} "
                      f"predicate={_range(ref['predicate'])}")
            print(f"scope: top {len(mapping['input_place_order'])} stack values in input-place order; "
                  'no cross-input, transaction binding or authorization')
        else:
            for edge in mapping['edges']:
                print(f"edge: {edge['source_place']} -> {edge['consumer_transition']}.{edge['consumer_port']}")
            print('scope: local assertion mapping; not a Script artifact')
        return 0
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, RuntimeError) as error:
        print(f'error: {error}')
        return 2
