"""Compile the restricted Forth assertion diamond into local Script artifacts."""
import argparse
from pathlib import Path

from fourthgraph.workflow.cpn_diamond import compile_forth_diamond
from fourthgraph.workflow.path_verify import PathError


def main(argv=None):
    parser = argparse.ArgumentParser(prog='4thgraph cpn compile-forth-diamond', description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--layout', choices=('merged', 'split'), default='merged')
    parser.add_argument('--no-optimize', action='store_true', help='retain duplicate formula checks for comparison')
    parser.add_argument('--output-dir', type=Path, help='write available Script artifacts to this directory')
    args = parser.parse_args(argv)
    try:
        report = compile_forth_diamond(args.source, layout=args.layout, optimize=not args.no_optimize)
        print(f"status: {report['status']}")
        print(f"layout: {report['layout']}")
        print(f"optimization: {'off' if args.no_optimize else 'on'}")
        print(f"source_identity: {report['source_identity']}")
        print(f"graph_identity: {report['graph_identity']}")
        print(f"root: {report['root']}")
        for edge in report['edges']:
            print(f"edge: {edge['transition']} {edge['direction']} {edge['port']} {edge['place']}")
        parts = [report] if args.layout == 'merged' else report['parts']
        for index, part in enumerate(parts, 1):
            print(f"boundary: {part['boundary']} ({part['status']})")
            for node in part['nodes']:
                refs = node['artifact_references']
                segment = refs[0]['predicate'] if refs else None
                location = f"{segment['start']}:{segment['end_exclusive']}" if segment else 'unavailable'
                print(f"node: {node['transition']} representative={node['representative']} predicate={location}")
            artifact = part['artifact']
            if artifact is not None:
                print(f"script_bytes: {artifact['bytes']}")
                print(f"script_sha256: {artifact['sha256']}")
                print(f"script_hex: {artifact['script_hex']}")
                if args.output_dir is not None:
                    args.output_dir.mkdir(parents=True, exist_ok=True)
                    filename = 'merged.script' if args.layout == 'merged' else f'part-{index}.script'
                    destination = args.output_dir / filename
                    destination.write_bytes(bytes.fromhex(artifact['script_hex']))
                    print(f'script_path: {destination}')
            for item in part['diagnostics']:
                print(f"diagnostic: {item['code']}: {item['reason']}")
        if args.layout == 'split':
            for item in report['diagnostics']:
                print(f"diagnostic: {item['code']}: {item['reason']}")
        print(f"scope: {report['scope']}")
        return 0 if report['status'] == 'compiled' else 2
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, RuntimeError, PathError) as error:
        print(f'error: {error}')
        return 2
