"""Compile the restricted Forth assertion diamond into local Script artifacts."""
import argparse
import ctypes
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from fourthgraph.workflow.cpn_diamond import compile_forth_diamond
from fourthgraph.workflow.path_verify import PathError


def _rename_new_directory(source, destination):
    """Publish a directory without ever replacing an existing path.

    Linux and macOS expose exclusive rename primitives; fail closed elsewhere
    or if the system lacks the primitive. Both paths must be on one filesystem.
    """
    if not (sys.platform.startswith('linux') or sys.platform == 'darwin'):
        raise OSError('atomic no-replace directory rename is unsupported on this platform')
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform.startswith('linux'):
        rename = getattr(libc, 'renameat2', None)
        if rename is None:
            raise OSError('atomic no-replace directory rename is unavailable')
        rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
        rename.restype = ctypes.c_int
        # AT_FDCWD, RENAME_NOREPLACE
        result = rename(-100, os.fsencode(source), -100, os.fsencode(destination), 1)
    elif sys.platform == 'darwin':
        rename = getattr(libc, 'renamex_np', None)
        if rename is None:
            raise OSError('atomic no-replace directory rename is unavailable')
        rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
        rename.restype = ctypes.c_int
        # RENAME_EXCL
        result = rename(os.fsencode(source), os.fsencode(destination), 4)
    if result != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(destination))


def _publish_artifacts(destination, artifacts):
    """Stage all outputs privately, then publish to a previously absent path."""
    destination = destination.absolute()
    if os.path.lexists(destination):
        raise PathError('output directory must not already exist')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='4thgraph-diamond-', dir=destination.parent) as temporary:
        stage = Path(temporary) / 'artifacts'
        stage.mkdir()
        for name, data in artifacts:
            (stage / name).write_bytes(data)
        # Exclusive rename also rejects paths created after the earlier check.
        # Cleanup is confined to the private temporary directory.
        _rename_new_directory(stage, destination)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='4thgraph cpn compile-forth-diamond', description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--layout', choices=('merged', 'split', 'split-same-script'), default='merged')
    parser.add_argument('--no-optimize', action='store_true', help='retain duplicate formula checks for comparison')
    parser.add_argument('--allow-input-subsets', action='store_true',
                        help='enable the bounded multi-input, per-rule subset Script profile')
    parser.add_argument('--output-dir', type=Path, help='publish available Script artifacts to a new directory')
    args = parser.parse_args(argv)
    try:
        report = compile_forth_diamond(args.source, layout=args.layout, optimize=not args.no_optimize,
                                       allow_input_subsets=args.allow_input_subsets)
        parts = report['parts'] if args.layout == 'split' else [report]
        published = False
        if args.output_dir is not None and report['status'] == 'compiled':
            if not parts or any(part['status'] != 'compiled' or part['artifact'] is None for part in parts):
                raise PathError('compiled layout has missing or unsupported required Script artifacts')
            artifacts = [(f'part-{index}.script' if args.layout == 'split' else 'merged.script',
                          bytes.fromhex(part['artifact']['script_hex']))
                         for index, part in enumerate(parts, 1)]
            _publish_artifacts(args.output_dir, artifacts)
            published = True
        print(f"status: {report['status']}")
        print(f"layout: {report['layout']}")
        print(f"optimization: {'off' if args.no_optimize else 'on'}")
        print(f"source_identity: {report['source_identity']}")
        print(f"graph_identity: {report['graph_identity']}")
        print(f"root: {report['root']}")
        for edge in report['edges']:
            print(f"edge: {edge['transition']} {edge['direction']} {edge['port']} {edge['place']}")
        for index, part in enumerate(parts, 1):
            print(f"boundary: {part['boundary']} ({part['status']})")
            print('input_places: ' + ', '.join(part['mapping']['input_place_order']))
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
                if published:
                    filename = f'part-{index}.script' if args.layout == 'split' else 'merged.script'
                    print(f'script_path: {args.output_dir / filename}')
            for item in part['diagnostics']:
                print(f"diagnostic: {item['code']}: {item['reason']}")
        for stage in report.get('logical_stages', ()):
            reference = stage['artifact_reference']
            digest = reference['sha256'] if reference is not None else 'unavailable'
            names = ','.join(node['transition'] for node in stage['nodes'])
            print(f"stage: {stage['transition']} root={stage['root']} boundary={stage['boundary']} "
                  f"nodes={names} same_script_sha256={digest}")
        if args.layout == 'split':
            for item in report['diagnostics']:
                print(f"diagnostic: {item['code']}: {item['reason']}")
        print(f"scope: {report['scope']}")
        return 0 if report['status'] == 'compiled' else 2
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, RuntimeError, PathError) as error:
        print(f'error: {error}')
        return 2
