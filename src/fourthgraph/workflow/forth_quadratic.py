"""Exact quadratic answers from an existing typed Forth CPN formula.

Real and complex solutions are a mathematical lift, not Script executions.
"""
import argparse
from fractions import Fraction
import json
from math import isqrt
from pathlib import Path

from fourthgraph.compiler.source import CompileError
from fourthgraph.workflow.complex_quadratic import _polynomial
from fourthgraph.workflow.forth_cpn import load_forth_graph
from fourthgraph.workflow.formula_constraints import compile_typed_model, typed_model_digest
from fourthgraph.workflow.logical_cpn import CPNError
from fourthgraph.workflow.path_verify import PathError, _json, _read

CERTIFICATE_SCHEMA = '4thgraph.forth-quadratic-certificate/1'
MODEL_SCHEMA = '4thgraph.forth-quadratic/1'
# Largest M for which the discriminant bound 5*M*M fits signed i64.
COEFFICIENT_LIMIT = 1_358_187_913


def _source_model(path, coefficients, domain):
    graph, shares, source_id = load_forth_graph(path)
    compiled = compile_typed_model(graph, shares, source_id=source_id, root=path.parent)
    source_model, _, variables, parameters, warnings, graph, source_digest = compiled
    names = ('z_re', 'z_im', 'a', 'b', 'c')
    if list(variables) != list(names) or parameters or warnings:
        raise PathError('quadratic profile requires the shared z_re,z_im,a,b,c variable places')
    rules = {rule['transition']: rule for rule in source_model['rules']}
    if len(source_model['rules']) != 2 or set(rules) != {'real', 'imag'}:
        raise PathError('quadratic profile requires exactly real and imag formula transitions')
    for rule in rules.values():
        if [item['place'] for item in rule['inputs']] != list(names):
            raise PathError('both components must use the same ordered quadratic input places')
    expected_shares = {frozenset((rule['transition'], item['port'])
                                 for rule in rules.values() for item in rule['inputs']
                                 if item['place'] == name) for name in names}
    actual_shares = [frozenset((item['transition'], item['port']) for item in group)
                     for group in source_model['must_share']]
    if len(actual_shares) != len(names) or set(actual_shares) != expected_shares:
        raise PathError('quadratic profile requires explicit shared bindings for all inputs')
    if (rules['real']['source'] != rules['imag']['source']
            or rules['real']['source_sha256'] != rules['imag']['source_sha256']
            or rules['real']['party'] != rules['imag']['party']):
        raise PathError('quadratic components must share one source and party')
    # Only the exact pinned parameterized profile has this explicitly defined
    # mathematical coefficient lift. Arbitrary user Forth graphs must retain
    # their own declared input domains, even when their formula looks alike.
    from fourthgraph.workflow.quadratic_package import GRAPH_SHA, FORMULA_SHA, SOURCE_MODEL_SHA
    lifted_profile = (source_id == 'forth-cpn-source-sha256/1:' + GRAPH_SHA
                      and source_digest == SOURCE_MODEL_SHA
                      and {rule['source_sha256'] for rule in rules.values()} == {FORMULA_SHA})
    if not lifted_profile and any(not variables[name][0] <= value <= variables[name][1]
                                  for name, value in zip(('a', 'b', 'c'), coefficients, strict=True)):
        raise PathError('coefficient exceeds the source-declared place range')
    a, b, c = coefficients
    # The imaginary component has a 2*a*x*y term. Its intermediate
    # polynomial coefficient can therefore be twice the input bound.
    actual = [_polynomial(rules[name], coefficient_limit=2 * COEFFICIENT_LIMIT,
                          input_constants=dict(zip(('a', 'b', 'c'), coefficients, strict=True)))
              for name in ('real', 'imag')]
    real = {(2, 0): a, (0, 2): -a, (1, 0): b, (0, 0): c}
    imag = {(1, 1): 2 * a, (0, 1): b}
    expected = [{key: value for key, value in part.items() if value} for part in (real, imag)]
    if actual != expected:
        raise PathError('actual Forth component formulas differ from the selected quadratic')
    source_bounds = {name: list(variables[name]) for name in ('a', 'b', 'c')}
    math_bounds = ({name: [-COEFFICIENT_LIMIT, COEFFICIENT_LIMIT] for name in ('a', 'b', 'c')}
                   if lifted_profile else
                   {name: [max(-COEFFICIENT_LIMIT, variables[name][0]),
                           min(COEFFICIENT_LIMIT, variables[name][1])] for name in ('a', 'b', 'c')})
    model = _make_model(source_id, source_digest, coefficients, domain,
                        {name: list(variables[name]) for name in ('z_re', 'z_im')})
    domains = {'source': source_bounds, 'mathematical': math_bounds,
               'candidate_script': source_bounds if lifted_profile else None}
    return model, domains


def _make_model(source_id, source_digest, coefficients, domain, candidate_bounds):
    """Construct the shared source-bound statement for source and package runs."""
    return {'schema': MODEL_SCHEMA, 'source_identity': source_id,
            'source_model_sha256': source_digest, 'coefficients': list(coefficients),
            'domain': domain, 'variable': 'z',
            'interpretation': 'unbounded real or complex lift of the compiled integer polynomial',
            'candidate_bounds': candidate_bounds}


def _canonical_roots(coefficients, domain):
    a, b, c = coefficients
    discriminant = b * b - 4 * a * c
    p, denominator = -b * (1 if a > 0 else -1), 2 * abs(a)
    if discriminant < 0 and domain == 'real':
        return discriminant, []
    signs = (0,) if discriminant == 0 else (-1, 1)
    return discriminant, [{'p': p, 'sign': sign, 'radicand': abs(discriminant), 'denominator': denominator,
                           'imaginary': int(discriminant < 0), 'multiplicity': 2 if sign == 0 else 1}
                          for sign in signs]


def _present(root):
    p, sign, d, q = (root[name] for name in ('p', 'sign', 'radicand', 'denominator'))
    square = isqrt(d)
    if square * square == d:
        if root['imaginary']:
            return {'real': str(Fraction(p, q)), 'imaginary': str(Fraction(sign * square, q)),
                    'kind': 'gaussian_rational', 'multiplicity': root['multiplicity']}
        return {'value': str(Fraction(p + sign * square, q)), 'kind': 'rational',
                'multiplicity': root['multiplicity']}
    radical = f"sqrt({d})" if not root['imaginary'] else f"i*sqrt({d})"
    symbol = '+' if sign > 0 else '-'
    return {'value': f'({p} {symbol} {radical})/{q}',
            'kind': 'complex_radical' if root['imaginary'] else 'real_radical',
            'multiplicity': root['multiplicity']}


def _input_error(coefficients, domain):
    if domain not in ('real', 'complex'):
        return {'status': 'unsupported', 'reason': 'domain must be real or complex'}, 2
    if (not isinstance(coefficients, (tuple, list)) or len(coefficients) != 3
            or any(type(value) is not int for value in coefficients)):
        return {'status': 'unsupported', 'reason': 'coefficients must be three exact integers'}, 2
    if any(abs(value) > COEFFICIENT_LIMIT for value in coefficients):
        return {'status': 'unsupported', 'reason': 'coefficient exceeds the supported integer range'}, 2
    if coefficients[0] == 0:
        return {'status': 'unsupported', 'reason': 'leading coefficient is zero; not a quadratic'}, 2
    return None


def solve_forth_quadratic(path, coefficients, *, domain='real', certificate=None,
                          expected_model_sha256=None, checker_sha256=None):
    """Compile the Forth source, derive exact roots and independently verify them."""
    invalid = _input_error(coefficients, domain)
    if invalid is not None:
        return invalid
    try:
        path = Path(path).resolve(strict=True)
        model, domains = _source_model(path, tuple(coefficients), domain)
    except (OSError, UnicodeError, CompileError, CPNError, PathError, TypeError, ValueError) as error:
        return {'status': 'unsupported', 'reason': str(error)}, 2
    result, code = _solve_model(model, coefficients, domain=domain, certificate=certificate,
                                expected_model_sha256=expected_model_sha256, checker_sha256=checker_sha256)
    result['coefficient_domains'] = domains
    return result, code


def _solve_model(model, coefficients, *, domain, certificate=None, expected_model_sha256=None,
                 checker_sha256=None, wasm_binary=None, wasm_serialized=None, serialized_sha256=None):
    """Reuse the existing host solver and independent checker on an approved model."""
    invalid = _input_error(coefficients, domain)
    if invalid is not None:
        return invalid
    if model.get('coefficients') != list(coefficients) or model.get('domain') != domain:
        return {'status': 'rejected', 'reason': 'model differs from requested coefficients or domain'}, 1
    model_hash = typed_model_digest(model)
    delta, generated = _canonical_roots(coefficients, domain)
    if certificate is None:
        cert = {'schema': CERTIFICATE_SCHEMA, 'model_sha256': model_hash, 'roots': generated}
        origin = 'locally generated from the compiled source model'
    else:
        cert, origin = certificate, 'caller-supplied'
        if not isinstance(cert, dict) or set(cert) != {'schema', 'model_sha256', 'roots'} or cert['schema'] != CERTIFICATE_SCHEMA:
            return {'status': 'rejected', 'reason': 'invalid quadratic certificate fields or schema',
                    'model': model, 'model_sha256': model_hash}, 1
    try:
        from fourthgraph.workflow.quadratic_certificate_wasm import verify_quadratic_wasm
        options = {} if wasm_binary is None else {'wasm_binary': wasm_binary}
        if wasm_serialized is not None:
            options.update(wasm_serialized=wasm_serialized, serialized_sha256=serialized_sha256)
        checked, code = verify_quadratic_wasm(model, cert['roots'],
                      expected_model_sha256=model_hash if expected_model_sha256 is None else expected_model_sha256,
                      certificate_model_sha256=cert['model_sha256'], checker_sha256=checker_sha256, **options)
    except (ImportError, OSError, RuntimeError) as error:
        return {'status': 'unsupported', 'reason': f'independent WASM checker unavailable: {error}',
                'model': model, 'model_sha256': model_hash}, 2
    except PathError as error:
        reason = str(error)
        unavailable = (reason.startswith('install Python WASM dependency:')
                       or reason.startswith('WASM checker trapped or exhausted')
                       or reason.startswith('WASM checker cannot be loaded:')
                       or reason == 'quadratic checker unexpectedly imports host capabilities')
        return {'status': 'unsupported' if unavailable else 'rejected', 'reason': reason,
                'model': model, 'model_sha256': model_hash}, 2 if unavailable else 1
    except (TypeError, ValueError, KeyError) as error:
        return {'status': 'rejected', 'reason': str(error), 'model': model, 'model_sha256': model_hash}, 1
    result = {'status': checked['status'], 'model': model, 'model_sha256': model_hash,
              'certificate': cert, 'certificate_origin': origin, 'verification': checked,
              'model_approval': ('caller-provided expected digest' if expected_model_sha256 is not None
                                 else 'locally compiled source; no independently approved digest supplied'),
              'scope': 'exact mathematical lift of the source; not a transaction or Script proof'}
    if code == 0:
        result.update(discriminant=delta, roots=[_present(root) for root in cert['roots']])
    return result, code


def main(argv=None):
    parser = argparse.ArgumentParser(prog='4thgraph cpn solve-forth-quadratic', description=__doc__)
    parser.add_argument('inputs', nargs='+', help='SOURCE A B C; or A B C with --package')
    parser.add_argument('--package', type=Path, help='run a previously built source-free package')
    parser.add_argument('--domain', choices=('real', 'complex'), default='real')
    parser.add_argument('--certificate', type=Path, help='verify a caller-supplied certificate JSON')
    parser.add_argument('--write-certificate', type=Path, help='write the certificate after successful verification')
    parser.add_argument('--expected-model-sha256', help='independently approved Forth model digest')
    parser.add_argument('--checker-sha256', help='independently approved WASM checker digest')
    parser.add_argument('--expected-package-sha256', help='independently approved package manifest digest')
    args = parser.parse_args(argv)
    try:
        if len(args.inputs) != (3 if args.package else 4):
            raise ValueError('expected A B C with --package, or SOURCE A B C otherwise')
        coefficients = [int(x) for x in (args.inputs if args.package else args.inputs[1:])]
        cert = _json(_read(args.certificate, 1024 * 1024)) if args.certificate else None
        if args.package:
            from fourthgraph.workflow.quadratic_package import solve_packaged_quadratic
            report, code = solve_packaged_quadratic(args.package, coefficients, domain=args.domain,
                                                   certificate=cert, expected_model_sha256=args.expected_model_sha256,
                                                   checker_sha256=args.checker_sha256,
                                                   expected_package_sha256=args.expected_package_sha256)
        else:
            if args.expected_package_sha256 is not None:
                raise ValueError('--expected-package-sha256 requires --package')
            report, code = solve_forth_quadratic(Path(args.inputs[0]), coefficients, domain=args.domain,
                                                 certificate=cert, expected_model_sha256=args.expected_model_sha256,
                                                 checker_sha256=args.checker_sha256)
        if code == 0 and args.write_certificate:
            args.write_certificate.write_text(json.dumps(report['certificate'], indent=2, sort_keys=True) + '\n',
                                              encoding='utf-8')
    except (OSError, UnicodeError, ValueError) as error:
        report, code = {'status': 'rejected', 'reason': str(error)}, 1
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return code
