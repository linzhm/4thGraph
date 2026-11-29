"""Build and run the pinned Forth quadratic profile without source at runtime.

This narrow package contains an existing candidate Script and a precompiled
independent WASM verifier. Its exact-answer producer remains 4thGraph's Python
host solver; it is not a Forth-compiled solver or a transaction package.
"""
import argparse
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import platform
import re
import sys
from tempfile import TemporaryDirectory

from fourthgraph.workflow.path_verify import PathError, _json, _read

SCHEMA = '4thgraph.forth-quadratic-package/1'
GRAPH_SHA = 'e2da658975f2fe495314e06b636cd5955bcf1fced85681f006ef8bdec880ba48'
FORMULA_SHA = '46029b3292ca19c45bee48831791a525a083f457b753c31b58e3cc7ac65ccb36'
SOURCE_MODEL_SHA = '5b124667e1345738dd07818b1c8b5c63753bd50bff09393f0b94146cbcf63cda'
SCRIPT_SHA = '7e1f714a7bc297659503bbc1cadc4df78592ee9d6e5562c47955b7fbfa5579c2'
CHECKER_SHA = '602afd6d0b9698a054937afcb5ec62ab2548a03713aa06f84ad8616aa240415d'
RUNNER = '''"""Run this package with the installed 4thGraph Python runtime."""\nfrom pathlib import Path\nfrom fourthgraph.workflow.quadratic_package import run_main\nif __name__ == '__main__':\n    raise SystemExit(run_main(Path(__file__).resolve().parent))\n'''


class UnsupportedPackage(PathError):
    """The local environment cannot produce or load the fixed profile."""


def _entry(path):
    raw = path.read_bytes()
    return {'file': path.name, 'bytes': len(raw), 'sha256': sha256(raw).hexdigest()}


def build_forth_quadratic(source, output):
    """Compile the trusted fixed Forth profile once and emit a local package."""
    from fourthgraph.workflow.forth_cpn import load_forth_graph
    from fourthgraph.workflow.formula_constraints import compile_assertion_mapping, compile_typed_model
    from fourthgraph.workflow.quadratic_certificate_wasm import WAT
    from fourthgraph.workflow.forth_quadratic import COEFFICIENT_LIMIT
    import wasmtime

    source = Path(source).resolve(strict=True)
    requested = Path(output)
    if requested.is_symlink():
        raise PathError('output directory must not be a symlink')
    output = requested.resolve()
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise PathError('output directory must be empty')
    graph, shares, source_id = load_forth_graph(source)
    model, _, variables, parameters, warnings, graph, source_digest = compile_typed_model(
        graph, shares, source_id=source_id, root=source.parent)
    if (source_id != 'forth-cpn-source-sha256/1:' + GRAPH_SHA or source_digest != SOURCE_MODEL_SHA
            or {r['source_sha256'] for r in model['rules']} != {FORMULA_SHA} or parameters or warnings):
        raise PathError('source does not match the trusted quadratic Forth profile')
    mapping = compile_assertion_mapping(model, variables, parameters, target='script',
                                        typed_graph=graph, allow_input_subsets=True)
    if mapping['status'] != 'compiled' or mapping['artifact']['sha256'] != SCRIPT_SHA:
        raise PathError('candidate Script does not match the trusted profile')
    script = bytes.fromhex(mapping['artifact']['script_hex'])
    wasm = bytes(wasmtime.wat2wasm(WAT))
    if sha256(wasm).hexdigest() != CHECKER_SHA:
        raise UnsupportedPackage('compiled WASM differs from the approved quadratic verifier profile')
    config = wasmtime.Config()
    config.consume_fuel = True
    engine = wasmtime.Engine(config)
    module = wasmtime.Module(engine, wasm)
    if module.imports:
        raise PathError('quadratic checker unexpectedly imports host capabilities')
    serialized = bytes(module.serialize())
    if not 0 < len(wasm) <= 1024 * 1024 or not 0 < len(serialized) <= 1024 * 1024:
        raise UnsupportedPackage('compiled checker exceeds package artifact size limit')
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='quadratic-package-', dir=output.parent) as tmp:
        stage = Path(tmp)
        (stage / 'candidate.script').write_bytes(script)
        (stage / 'checker.wasm').write_bytes(wasm)
        (stage / 'checker.cwasm').write_bytes(serialized)
        (stage / 'run.py').write_text(RUNNER, encoding='utf-8')
        manifest = {
            'schema': SCHEMA,
            'source': {'graph_sha256': GRAPH_SHA, 'formula_sha256': FORMULA_SHA,
                       'typed_model_sha256': source_digest, 'source_identity': source_id},
            'source_inputs': [{'file': source.name, 'sha256': GRAPH_SHA},
                              {'file': model['rules'][0]['source'], 'sha256': FORMULA_SHA}],
            'artifacts': {name: _entry(stage / name) for name in ('run.py', 'candidate.script', 'checker.wasm', 'checker.cwasm')},
            'parameters': {'coefficients': ['a', 'b', 'c'], 'coefficient_range_inclusive': [-COEFFICIENT_LIMIT, COEFFICIENT_LIMIT],
                           'candidate_coefficient_range_inclusive': [-1_000_000, 1_000_000],
                           'task_parameters': ['a', 'b', 'c', 'domain'], 'candidate_witness': ['z_re', 'z_im'],
                           'candidate_witness_range_inclusive': [-10, 10],
                           'a_nonzero': True, 'domains': ['real', 'complex'],
                           'candidate_stack_bottom_to_top': mapping['input_place_order']},
            'cpn_report': {'places': [p.name for p in graph.places],
                           'transitions': [t.name for t in graph.transitions],
                           'join_nodes': [], 'bindings': mapping['edges'],
                           'conjunction': mapping['conjunction'],
                           'layout': 'one Script; two formula predicates',
                           'alternatives': 'diamond layout and --no-optimize are not available for this graph'},
            'runtime_dependencies': ['4thGraph Python runtime', 'Python wasmtime'],
            'compiled_checker_environment': {'wasmtime': version('wasmtime'), 'system': platform.system(),
                                             'machine': platform.machine(), 'consume_fuel': True},
            'execution_scope': {'solver': 'existing Python host quadratic solver',
                                'verifier': 'Wasmtime loads build-time serialized native module; same platform and engine required',
                                'script': 'bounded Gaussian-integer candidate only; no a!=0 or completeness',
                                'trust': 'external approval of manifest SHA required; run.py itself must be trusted before execution',
                                'transactions': 'not generated or validated'},
        }
        (stage / 'manifest.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        manifest_entry = _entry(stage / 'manifest.json')
        if output.exists() and (not output.is_dir() or any(output.iterdir())):
            raise PathError('output directory must remain empty')
        # Rename over an existing empty directory where the platform permits it.
        # Never delete the caller's directory first: if rename fails it remains.
        stage.rename(output)
    return {'status': 'built', 'output': str(output), 'manifest_sha256': manifest_entry['sha256'], 'manifest': manifest_entry,
            'artifacts': manifest['artifacts'], 'source': manifest['source'],
            'source_inputs': manifest['source_inputs'],
            'cpn_report': manifest['cpn_report'], 'parameters': manifest['parameters'],
            'runtime_dependencies': manifest['runtime_dependencies'],
            'compiled_checker_environment': manifest['compiled_checker_environment'], 'scope': manifest['execution_scope']}


def _load_package(package, expected_package_sha256=None):
    root = Path(package).resolve(strict=True)
    if not root.is_dir():
        raise PathError('package must be a directory')
    raw = _read(root / 'manifest.json', 1024 * 1024)
    digest = sha256(raw).hexdigest()
    if not isinstance(expected_package_sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', expected_package_sha256):
        raise PathError('expected package digest from a trusted source is required as lowercase SHA-256')
    if digest != expected_package_sha256:
        raise PathError('package manifest differs from the supplied expected digest')
    manifest = _json(raw)
    if (not isinstance(manifest, dict) or manifest.get('schema') != SCHEMA
            or manifest.get('source') != {'graph_sha256': GRAPH_SHA, 'formula_sha256': FORMULA_SHA,
                                           'typed_model_sha256': SOURCE_MODEL_SHA,
                                           'source_identity': 'forth-cpn-source-sha256/1:' + GRAPH_SHA}):
        raise PathError('package is not the trusted Forth quadratic profile')
    artifacts = manifest.get('artifacts')
    if not isinstance(artifacts, dict) or set(artifacts) != {'run.py', 'candidate.script', 'checker.wasm', 'checker.cwasm'}:
        raise PathError('package artifacts are incomplete')
    contents = {}
    for name in ('run.py', 'candidate.script', 'checker.wasm', 'checker.cwasm'):
        entry = artifacts[name]
        path = (root / name).resolve(strict=True)
        if (path.parent != root or not isinstance(entry, dict) or set(entry) != {'file', 'bytes', 'sha256'}
                or entry['file'] != name or type(entry['bytes']) is not int or not 0 < entry['bytes'] <= 1024 * 1024):
            raise PathError(f'invalid package artifact: {name}')
        data = _read(path, 1024 * 1024)
        if len(data) != entry['bytes'] or sha256(data).hexdigest() != entry['sha256']:
            raise PathError(f'package artifact mismatch: {name}')
        contents[name] = data
    if sha256(contents['candidate.script']).hexdigest() != SCRIPT_SHA:
        raise PathError('candidate Script differs from the trusted Forth profile')
    if sha256(contents['checker.wasm']).hexdigest() != CHECKER_SHA:
        raise PathError('WASM differs from the approved quadratic verifier profile')
    return manifest, contents, digest


def solve_packaged_quadratic(package, coefficients, *, domain='real', certificate=None,
                             expected_model_sha256=None, checker_sha256=None, expected_package_sha256=None):
    """Run the existing Python solver and precompiled verifier from a package."""
    from fourthgraph.workflow.forth_quadratic import COEFFICIENT_LIMIT, _input_error, _make_model, _solve_model
    invalid = _input_error(coefficients, domain)
    if invalid is not None:
        return invalid
    try:
        manifest, contents, package_digest = _load_package(package, expected_package_sha256)
        environment = {'wasmtime': version('wasmtime'), 'system': platform.system(),
                       'machine': platform.machine(), 'consume_fuel': True}
        if manifest.get('compiled_checker_environment') != environment:
            return {'status': 'unsupported', 'reason': 'precompiled checker requires the build platform and Wasmtime version'}, 2
        checker_digest = sha256(contents['checker.wasm']).hexdigest()
        if checker_sha256 is not None and checker_sha256 != checker_digest:
            raise PathError('checker differs from independent approval')
        model = _make_model('forth-cpn-source-sha256/1:' + GRAPH_SHA, SOURCE_MODEL_SHA,
                            coefficients, domain, {'z_re': [-10, 10], 'z_im': [-10, 10]})
        result, code = _solve_model(model, coefficients, domain=domain, certificate=certificate,
                                    expected_model_sha256=expected_model_sha256, checker_sha256=checker_digest,
                                    wasm_binary=contents['checker.wasm'], wasm_serialized=contents['checker.cwasm'],
                                    serialized_sha256=manifest['artifacts']['checker.cwasm']['sha256'])
        result['coefficient_domains'] = {
            'source': {name: [-1_000_000, 1_000_000] for name in ('a', 'b', 'c')},
            'mathematical': {name: [-COEFFICIENT_LIMIT, COEFFICIENT_LIMIT] for name in ('a', 'b', 'c')},
            'candidate_script': {name: [-1_000_000, 1_000_000] for name in ('a', 'b', 'c')},
        }
        result['package'] = {'manifest_sha256': package_digest,
                             'approval': 'caller-provided expected digest matched; independent approval is caller responsibility',
                             'source_read_at_runtime': False, 'source_compilation_at_runtime': False,
                             'solver': 'existing 4thGraph Python host solver',
                             'checker': 'build-time serialized checker loaded by Wasmtime',
                             'launcher_trust': 'run.py must be trusted before invoking it directly'}
        return result, code
    except ImportError as error:
        return {'status': 'unsupported', 'reason': f'independent WASM checker unavailable: {error}'}, 2
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
        return {'status': 'rejected', 'reason': str(error)}, 1


def build_main(argv=None):
    parser = argparse.ArgumentParser(prog='4thgraph cpn build-forth-quadratic', description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        report, code = build_forth_quadratic(args.source, args.output), 0
    except (UnsupportedPackage, ImportError) as error:
        report, code = {'status': 'unsupported', 'reason': str(error)}, 2
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
        report, code = {'status': 'rejected', 'reason': str(error)}, 1
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return code


def run_main(package, argv=None):
    parser = argparse.ArgumentParser(prog='quadratic-package', description=__doc__)
    parser.add_argument('a', type=int)
    parser.add_argument('b', type=int)
    parser.add_argument('c', type=int)
    parser.add_argument('--domain', choices=('real', 'complex'), default='real')
    parser.add_argument('--certificate', type=Path)
    parser.add_argument('--write-certificate', type=Path)
    parser.add_argument('--expected-model-sha256')
    parser.add_argument('--expected-package-sha256')
    parser.add_argument('--checker-sha256')
    args = parser.parse_args(argv)
    try:
        cert = _json(_read(args.certificate, 1024 * 1024)) if args.certificate else None
        report, code = solve_packaged_quadratic(package, [args.a, args.b, args.c], domain=args.domain,
                                               certificate=cert, expected_model_sha256=args.expected_model_sha256,
                                               checker_sha256=args.checker_sha256,
                                               expected_package_sha256=args.expected_package_sha256)
        if code == 0 and args.write_certificate:
            with args.write_certificate.open('x', encoding='utf-8') as output:
                output.write(json.dumps(report['certificate'], indent=2, sort_keys=True) + '\n')
    except (OSError, ValueError, TypeError) as error:
        report, code = {'status': 'rejected', 'reason': str(error)}, 1
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return code
