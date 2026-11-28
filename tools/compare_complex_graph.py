#!/usr/bin/env python3
"""Offline, reversible V2 graph/build and rule-isolation experiment.

Inputs are copied to temporary directories; only the existing CPN JSON IR and
compiler are used. The optional Forth file emits a JSON instance to stdout and
is an experiment, not a second production format. No keys or network are used.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from fourthgraph import PROJECT_VERSION
from fourthgraph.workflow.complex_quadratic import check, describe
from fourthgraph.workflow.formula_constraints import _digest
from fourthgraph.workflow.gaussian_certificate import verify

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'projects/workflow-examples/joint-complex-quadratic'
POINTS = (('i', 0, 1), ('minus_i', 0, -1), ('one', 1, 0), ('two', 2, 0), ('zero', 0, 0))
PINNED = {'two.json': '8c809e51f87f4b5050c69f0d8d0bde6116cbf3aace7de115e6b41a9275805d44',
          'forth/a.fth': '21cd05644daf964a52856c0c181a0f7041d9b3e19ccb74d93ba0d18b1d30832e',
          'forth/b.fth': '0b8c040688466e2674993bb97971356c067f13a76080cdc14a0ef9288bdbc7df'}
GRAPH_PIN = '8ad02638ae920c50d1d66437eeeb2d39068878538aa5ca257e8df27aecd7253c'
EXPECTED = {
    'baseline': [({'A': True, 'B': True}, 'accepted'), ({'A': True, 'B': False}, 'rejected'),
                 ({'A': False, 'B': True}, 'rejected'), ({'A': False, 'B': False}, 'rejected'),
                 ({'A': False, 'B': False}, 'rejected')],
    'b_two': [({'A': True, 'B': True}, 'accepted'), ({'A': True, 'B': False}, 'rejected'),
              ({'A': False, 'B': False}, 'rejected'), ({'A': False, 'B': True}, 'rejected'),
              ({'A': False, 'B': False}, 'rejected')],
    'a_only': [({'A': True}, 'accepted'), ({'A': True}, 'accepted'),
               ({'A': False}, 'rejected'), ({'A': False}, 'rejected'), ({'A': False}, 'rejected')],
}


def _hash(data):
    return sha256(data).hexdigest()


def _graph(source):
    # The graph and explicit shared-port groups are the CPN semantic input;
    # spec_sha256 separately binds the exact original JSON serialization.
    return {'graph': source['graph'], 'must_share': source['must_share']}


def _certificate(model, kind):
    # The root lists below are fixed experimental evidence, never a solver.
    # They are explicitly rebound to the model of THIS experimental instance.
    roots = [{'name': 'A', 'roots': [[0, 1], [0, -1]]}]
    if kind != 'a_only':
        roots.append({'name': 'B', 'roots': [[0, 1], [2 if kind == 'b_two' else 1, 0]]})
    return {'schema': '4thgraph.gaussian-roots/1', 'model_sha256': _digest(model),
            'rules': roots, 'intersection': [[0, 1], [0, -1]] if kind == 'a_only' else [[0, 1]]}


def _build(folder, kind, gforth):
    spec = folder / 'two.json'
    source, model, _, warnings = describe(spec, 'complex')
    if warnings:
        raise ValueError('unexpected ambiguous graph wiring')
    predicates = [{'transition': rule['transition'], 'party': rule['party'],
                   'bytes': len(bytes.fromhex(rule['predicate_script_hex'])),
                   'sha256': rule['predicate_script_sha256'], 'hex': rule['predicate_script_hex']}
                  for rule in source['rules']]
    results = []
    for name, real, imag in POINTS:
        candidate = folder / 'experiment-candidate.json'
        candidate.write_text(json.dumps({'values': {'z_re': real, 'z_im': imag}}) + '\n', encoding='utf-8')
        result, code = check(spec, candidate, 'complex', gforth=gforth)
        if code != (0 if result['status'] == 'accepted' else 1) or result['forth_execution']['status'] != 'executed':
            raise ValueError(f'{kind}: candidate execution did not produce its expected acceptance/rejection')
        if not result['results'] or not all(row.get('forth_compiled_script_executed') is True for row in result['results']):
            raise ValueError(f'{kind}: development Script execution evidence missing')
        grouped = {}
        for row in result['results']:
            grouped.setdefault(row['party'], []).append(row['accepted'])
        results.append({'case': name, 'z': [real, imag], 'status': result['status'], 'exit_code': code,
                        'party_pass': {party: all(flags) for party, flags in grouped.items()},
                        'residuals': [[row['transition'], row['residual']] for row in result['results']],
                        'forth': result['forth_execution']['backend'],
                        'script': 'development evaluator'})
    cert = _certificate(model, kind)
    checked, code = verify(model, cert, _digest(model))
    if code != 0 or checked['checker']['backend'] != 'wasmtime' or checked['checker']['host_imports'] != 0:
        raise ValueError(f'experiment certificate was not verified: {checked}')
    expected = EXPECTED[kind]
    if [(row['party_pass'], row['status']) for row in results] != expected:
        raise ValueError(f'{kind}: candidate matrix does not match the independently specified expected outcomes')
    for row, (party_pass, status) in zip(results, expected, strict=True):
        row['expected_party_pass'] = party_pass
        row['expected_status'] = status
    _, real_model, _, _ = describe(spec, 'real')
    real_cert = _certificate(real_model, kind)
    real_cert['intersection'] = []
    real_checked, code = verify(real_model, real_cert, _digest(real_model))
    if (code != 0 or real_checked['intersection'] != [] or real_checked['checker']['backend'] != 'wasmtime'
            or real_checked['checker']['host_imports'] != 0):
        raise ValueError(f'{kind}: real-domain certificate did not verify the expected empty intersection')
    return {'graph': _graph(source), 'graph_sha256': _digest(_graph(source)),
            'raw_spec_sha256': _hash(spec.read_bytes()), 'source_model_sha256': _digest(source),
            'model_sha256': _digest(model),
            'source_sha256': {name: _hash((folder / 'forth' / f'{name}.fth').read_bytes()) for name in ('a', 'b')},
            'predicates': predicates, 'candidates': results,
            'certificate': {'status': checked['status'], 'domain': checked['domain'],
                            'intersection': checked['intersection'], 'roots': cert['rules'],
                            'model_sha256': cert['model_sha256'], 'checker': checked['checker'],
                            'approval': 'experiment rebinds fixed root evidence to this model; no independent signed approval'},
            'real_certificate': {'status': real_checked['status'], 'intersection': real_checked['intersection'],
                                 'model_sha256': _digest(real_model), 'checker': real_checked['checker']}}


def _copy(destination):
    shutil.copytree(EXAMPLE, destination)
    return destination


def _variant_formula(folder):
    path = folder / 'forth/b.fth'
    original = path.read_text(encoding='utf-8')
    real_old = 're re int* im im int* int- re int- im int+'
    real_new = 're re int* im im int* int- 2 re int* int- im int+'
    imag_old = '2 re int* im int* re int- im int- 1 int+'
    imag_new = '2 re int* im int* re int- 2 im int* int- 2 int+'
    if original.count(real_old) != 1 or original.count(imag_old) != 1:
        raise ValueError('B formula no longer matches the pinned experimental input')
    changed = original.replace(real_old, real_new).replace(imag_old, imag_new)
    changed = changed.replace('B: z-i times z-1 = 0', 'B: z-i times z-2 = 0')
    changed = changed.replace('Expanded as z*z - z - i*z + i', 'Expanded as z*z - 2*z - i*z + 2*i')
    path.write_text(changed, encoding='utf-8')


def _variant_graph(folder):
    path = folder / 'two.json'
    spec = json.loads(path.read_text(encoding='utf-8'))
    spec['graph']['transitions'] = [t for t in spec['graph']['transitions'] if t['metadata']['party'] == 'A']
    spec['must_share'] = [[endpoint for endpoint in group if endpoint['transition'].startswith('a_')]
                          for group in spec['must_share']]
    path.write_text(json.dumps(spec, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def _generator_output(path, gforth):
    proc = subprocess.run([gforth, str(path), '-e', 'bye'], text=True, capture_output=True, timeout=15)
    if proc.returncode:
        raise RuntimeError(f'Forth graph experiment failed: {proc.stderr.strip()}')
    # Existing CPN JSON parser remains the sole parser of the generated object.
    return proc.stdout.encode('utf-8')


def experiment(gforth, forth_graph=None):
    binary = shutil.which(gforth)
    if not binary:
        raise RuntimeError('Gforth executable not found')
    engine_run = subprocess.run([binary, '--version'], check=True, text=True, capture_output=True, timeout=10)
    engine_version = (engine_run.stdout + engine_run.stderr).strip()
    pinned_inputs = {name: _hash((EXAMPLE / name).read_bytes()) for name in PINNED}
    if pinned_inputs != PINNED:
        raise RuntimeError('pinned V2 source or JSON input differs; review the changed baseline explicitly')
    if forth_graph is not None and _hash(Path(forth_graph).read_bytes()) != GRAPH_PIN:
        raise RuntimeError('pinned Forth graph experiment differs; review the changed generator explicitly')
    with TemporaryDirectory(prefix='4thgraph-deterministic-graph-') as temp:
        root = Path(temp)
        base1 = _copy(root / 'json-1')
        base2 = _copy(root / 'json-2')
        builds = {'json_1': _build(base1, 'baseline', binary),
                  'json_2': _build(base2, 'baseline', binary)}
        comparisons = {'json_repeat_identical': builds['json_1'] == builds['json_2']}
        if forth_graph is not None:
            source = _copy(root / 'forth-graph')
            generated = _generator_output(Path(forth_graph).resolve(strict=True), binary)
            (source / 'two.json').write_bytes(generated)
            builds['forth_graph'] = _build(source, 'baseline', binary)
            source2 = _copy(root / 'forth-graph-2')
            generated2 = _generator_output(Path(forth_graph).resolve(strict=True), binary)
            (source2 / 'two.json').write_bytes(generated2)
            builds['forth_graph_2'] = _build(source2, 'baseline', binary)
            comparisons['forth_repeat_identical'] = generated == generated2 and builds['forth_graph'] == builds['forth_graph_2']
            first, second = builds['json_1'], builds['forth_graph']
            comparisons.update(forth_graph_same_normalized_graph=first['graph'] == second['graph'],
                               forth_graph_same_predicate_bytes=first['predicates'] == second['predicates'],
                               forth_graph_same_candidate_matrix=first['candidates'] == second['candidates'],
                               forth_graph_same_certificate_result=(first['certificate']['status'], first['certificate']['intersection']) ==
                                   (second['certificate']['status'], second['certificate']['intersection']),
                               forth_graph_same_real_certificate_result=(first['real_certificate']['status'], first['real_certificate']['intersection']) ==
                                   (second['real_certificate']['status'], second['real_certificate']['intersection']),
                               forth_graph_same_raw_json=first['raw_spec_sha256'] == second['raw_spec_sha256'],
                               forth_graph_same_model_digest=first['model_sha256'] == second['model_sha256'])
            old = json.loads((EXAMPLE / 'certificates/two-complex.json').read_text(encoding='utf-8'))
            _, generated_model, _, _ = describe(source / 'two.json', 'complex')
            old_check, old_code = verify(generated_model, old, _digest(generated_model))
            comparisons['original_certificate_on_forth_instance'] = {'status': old_check['status'], 'exit_code': old_code,
                                                                     'reason': old_check['reason']}
            if (first['raw_spec_sha256'] != second['raw_spec_sha256'] and
                    (old_code != 1 or old_check['reason'] != 'certificate_model_mismatch')):
                raise RuntimeError('original certificate unexpectedly accepted on a different source instance')
        rule = _copy(root / 'changed-formula')
        _variant_formula(rule)
        builds['changed_formula'] = _build(rule, 'b_two', binary)
        graph = _copy(root / 'changed-topology')
        _variant_graph(graph)
        builds['a_only_topology'] = _build(graph, 'a_only', binary)
        base, changed, topology = builds['json_1'], builds['changed_formula'], builds['a_only_topology']
        comparisons.update(formula_variant_same_raw_graph=base['raw_spec_sha256'] == changed['raw_spec_sha256'],
                           formula_variant_same_normalized_graph=base['graph'] == changed['graph'],
                           formula_variant_only_b_source_changed=(base['source_sha256']['a'] == changed['source_sha256']['a'] and
                               base['source_sha256']['b'] != changed['source_sha256']['b']),
                           formula_variant_unchanged_a_predicates=base['predicates'][:2] == changed['predicates'][:2],
                           formula_variant_changed_b_predicates=all(a['hex'] != b['hex'] for a, b in
                               zip(base['predicates'][2:], changed['predicates'][2:], strict=True)),
                           topology_variant_sources_unchanged=base['source_sha256'] == topology['source_sha256'],
                           topology_variant_graph_changed=base['graph'] != topology['graph'],
                           topology_variant_a_predicates_unchanged=base['predicates'][:2] == topology['predicates'])
        if not all(comparisons[key] for key in ('json_repeat_identical', 'formula_variant_same_raw_graph',
                'formula_variant_same_normalized_graph', 'formula_variant_only_b_source_changed',
                'formula_variant_unchanged_a_predicates', 'formula_variant_changed_b_predicates',
                'topology_variant_sources_unchanged', 'topology_variant_graph_changed',
                'topology_variant_a_predicates_unchanged')):
            raise RuntimeError('an isolation or determinism comparison failed')
        if forth_graph is not None and not all(comparisons[k] for k in (
                'forth_repeat_identical',
                'forth_graph_same_normalized_graph', 'forth_graph_same_predicate_bytes',
                'forth_graph_same_candidate_matrix', 'forth_graph_same_certificate_result',
                'forth_graph_same_real_certificate_result')):
            raise RuntimeError('Forth graph experiment differs from the JSON graph')
        return {'schema': '4thgraph.experiment.complex-graph/1', 'status': 'passed',
                'toolchain': {'python': sys.version.split()[0], 'fourthgraph': PROJECT_VERSION,
                              'gforth': engine_version, 'gforth_binary_sha256': _hash(Path(binary).read_bytes()),
                              'wasmtime': version('wasmtime'),
                              'compiler_source_sha256': {name: _hash((ROOT / 'src/fourthgraph' / name).read_bytes())
                                  for name in ('workflow/formula_constraints.py', 'workflow/complex_quadratic.py',
                                               'compiler/script_formula.py', 'compiler/script_builder.py',
                                               'compiler/source.py', 'compiler/ranges.py',
                                               'workflow/complex_gforth.py', 'workflow/complex_formula_host.fth',
                                               'workflow/gaussian_certificate.py')}},
                'inputs': {'experiment_base_reference': '702b90f3ad56cffaa14f5dc6d1b9d4d7cc4b71b2',
                           'source_json': str(EXAMPLE / 'two.json'),
                           'pinned_sha256': pinned_inputs,
                           'forth_graph': str(Path(forth_graph).resolve()) if forth_graph else None,
                           'forth_graph_sha256': _hash(Path(forth_graph).read_bytes()) if forth_graph else None},
                'builds': builds, 'comparisons': comparisons,
                'scope': {'script': 'predicate fragments in development evaluator; not delivery locks or node execution',
                          'forth': 'Gforth executes rule source; optional Forth graph emits existing CPN JSON only',
                          'wasm': 'independently checks fixed root certificates over compiled models; compiler is trusted',
                          'graph_variant': 'A-only topology, not OR; OR is not supported in this profile',
                          'chain_gang': 'not run; no V2 transaction or consensus claim',
                          'artifacts': 'temporary experiment copies, not production authoring format'}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gforth', default=os.environ.get('GFORTH', 'gforth'))
    parser.add_argument('--forth-graph', type=Path, help='optional experimental Forth generator')
    args = parser.parse_args()
    try:
        report = experiment(args.gforth, args.forth_graph)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, ImportError) as error:
        print(json.dumps({'status': 'error', 'reason': str(error)}, indent=2, sort_keys=True))
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
