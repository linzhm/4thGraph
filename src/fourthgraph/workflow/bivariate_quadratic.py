"""Exact, source-bound solution of two restricted bivariate quadratics.

This is a mathematical lift of two typed Forth polynomial rules, not a Forth
or Script execution over real or complex inputs.  The independent checker
substitutes each exact point in the original equations and checks all sign
branches.  It accepts only the canonical certificate encoding below.
"""
import argparse
from fractions import Fraction
import json
from pathlib import Path

from fourthgraph.workflow.complex_quadratic import _polynomial
from fourthgraph.workflow.forth_cpn import load_forth_graph
from fourthgraph.workflow.formula_constraints import compile_typed_model, typed_model_digest
from fourthgraph.workflow.path_verify import PathError, _json, _read

COEFFICIENTS = ('p1', 'q1', 'r1', 'c1', 'p2', 'q2', 'r2', 'c2')
MODEL_SCHEMA = '4thgraph.bivariate-quadratic/1'
CERTIFICATE_SCHEMA = '4thgraph.bivariate-quadratic-certificate/1'


def _rational(value):
    if (not isinstance(value, list) or len(value) != 2 or
        any(type(v) is not int for v in value) or value[1] <= 0):
        raise ValueError('invalid rational encoding')
    # A malformed certificate is untrusted. The supported equations have
    # bounded integer coefficients; this cap prevents unbounded integer work.
    if abs(value[0]) > 10**18 or value[1] > 10**18:
        raise ValueError('rational exceeds certificate bound')
    result = Fraction(*value)
    if [result.numerator, result.denominator] != value:
        raise ValueError('noncanonical rational encoding')
    return result


def _encode(value):
    value = Fraction(value)
    return [value.numerator, value.denominator]


def _profile(rows):
    (p, q, r, c), (s, t, w, d) = rows
    if q == 0 and t == 0 and (det := p*w - s*r) != 0:
        # x² and y² are the unique solution of the two linear equations.
        return 'diagonal', Fraction(-c*w + r*d, det), Fraction(-p*d + s*c, det)
    if p == r and s == w and (det := p*t - s*q) != 0:
        # Solve first for A=x²+y² and B=xy, then use (x±y)²=A±2B.
        a, b = Fraction(-c*t + q*d, det), Fraction(-p*d + s*c, det)
        return 'symmetric', a + 2*b, a - 2*b
    raise ValueError('unsupported or degenerate bivariate quadratic profile')


def _signs(radicand):
    return (0,) if radicand == 0 else (-1, 1)


def _point(family, s, t):
    if family == 'diagonal':
        x, y = (Fraction(s), Fraction(0)), (Fraction(0), Fraction(t))
    else:
        x, y = (Fraction(s, 2), Fraction(t, 2)), (Fraction(s, 2), Fraction(-t, 2))
    return {'x': [_encode(x[0]), _encode(x[1])], 'y': [_encode(y[0]), _encode(y[1])]}


def _substitute(row, u, v, x, y):
    """Return coefficients of 1 and uv after exact substitution.

    u² and v² are rational; do not combine sqrt(u²)*sqrt(v²) into one
    square root, which would be wrong for two negative radicands.
    """
    p, q, r, c = row
    xu, xv = x
    yu, yv = y
    constant = p*(xu*xu*u + xv*xv*v) + q*(xu*yu*u + xv*yv*v) + r*(yu*yu*u + yv*yv*v) + c
    uv = 2*p*xu*xv + q*(xu*yv + xv*yu) + 2*r*yu*yv
    return constant, uv


def verify_bivariate(model, certificate):
    """Independently verify the original equations and canonical branch set.

    Success proves completeness only for this supported non-singular profile.
    Fraction identities in the formal basis are sufficient for soundness;
    distinctness follows from the invertible coordinate transform, even when
    the two radicals are algebraically dependent. This low-level function
    requires an independently reconstructed or approved model; use
    solve_forth_bivariate to reconstruct it from Forth source and inputs.
    """
    try:
        if not isinstance(model, dict) or model.get('schema') != MODEL_SCHEMA:
            raise ValueError('invalid model')
        domain, rows = model.get('domain'), model.get('coefficients')
        if domain not in ('real', 'complex') or not isinstance(rows, list) or len(rows) != 2:
            raise ValueError('invalid model domain or coefficients')
        if any(not isinstance(row, list) or len(row) != 4 or
               any(type(v) is not int or abs(v) > 1000 for v in row) for row in rows):
            raise ValueError('invalid coefficient profile')
        if (not isinstance(certificate, dict) or set(certificate) !=
            {'schema', 'model_sha256', 'family', 'radicands', 'points'} or
            certificate['schema'] != CERTIFICATE_SCHEMA or
            certificate['model_sha256'] != typed_model_digest(model)):
            raise ValueError('certificate model or profile mismatch')
        family = certificate['family']
        radicands = certificate['radicands']
        if not isinstance(radicands, list) or len(radicands) != 2:
            raise ValueError('invalid radicands')
        u, v = map(_rational, radicands)
        (p, q, r, c), (s, t, w, d) = rows
        # This independently checks the producer's elimination, including
        # the empty-real-set case where no point can be substituted.
        if family == 'diagonal':
            if q != 0 or t != 0 or p*w-s*r == 0 or p*u+r*v+c != 0 or s*u+w*v+d != 0:
                raise ValueError('invalid diagonal elimination witness')
        elif family == 'symmetric':
            a, b = (u+v)/2, (u-v)/4
            if p != r or s != w or p*t-s*q == 0 or p*a+q*b+c != 0 or s*a+t*b+d != 0:
                raise ValueError('invalid symmetric elimination witness')
        else:
            raise ValueError('unsupported certificate family')
        points = certificate['points']
        if not isinstance(points, list) or len(points) > 4:
            raise ValueError('invalid point list')
        # Independently enumerate the two quadratic branches, including a
        # single zero branch for each zero radicand.
        u_signs = (0,) if u == 0 else (-1, 1)
        v_signs = (0,) if v == 0 else (-1, 1)
        expected = set() if domain == 'real' and (u < 0 or v < 0) else {
            (s, t) for s in u_signs for t in v_signs}
        seen = set()
        for point in points:
            if not isinstance(point, dict) or set(point) != {'x', 'y'}:
                raise ValueError('invalid point')
            if any(not isinstance(point[k], list) or len(point[k]) != 2 for k in ('x', 'y')):
                raise ValueError('invalid coordinate')
            x, y = tuple(map(_rational, point['x'])), tuple(map(_rational, point['y']))
            if family == 'diagonal':
                if x[1] != 0 or y[0] != 0:
                    raise ValueError('noncanonical point branch')
                s, t = x[0], y[1]
            else:
                if x[0] != y[0] or x[1] != -y[1]:
                    raise ValueError('noncanonical point branch')
                s, t = 2*x[0], 2*x[1]
            if (s, t) not in expected or (s, t) in seen:
                raise ValueError('unexpected or duplicate point branch')
            if any(_substitute(row, u, v, x, y) != (0, 0) for row in rows):
                raise ValueError('point does not satisfy both original equations')
            seen.add((s, t))
        if seen != expected:
            raise ValueError('incomplete point branches')
        return {'status': 'verified', 'complete': True, 'points_checked': len(points),
                'scope': 'exact host verification of the restricted family; no Script or transaction proof'}, 0
    except (KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError) as error:
        return {'status': 'rejected', 'complete': False, 'reason': str(error)}, 1


def _source_model(path, coefficients, domain):
    graph, shares, source_id = load_forth_graph(path)
    compiled = compile_typed_model(graph, shares, source_id=source_id, root=path.parent)
    source, _, variables, parameters, warnings, graph, digest = compiled
    if list(variables) != ['x', 'y', *COEFFICIENTS] or parameters or warnings:
        raise PathError('expected ten explicitly wired x,y and coefficient places')
    if any(not variables[name][0] <= coefficients[name] <= variables[name][1] for name in COEFFICIENTS):
        raise PathError('coefficient exceeds source-declared place range')
    rules = {rule['transition']: rule for rule in source['rules']}
    if len(source['rules']) != 2 or set(rules) != {'eq1', 'eq2'}:
        raise PathError('expected exactly eq1 and eq2 transitions')
    for i in (1, 2):
        names = ['x', 'y', *(f'{n}{i}' for n in ('p','q','r','c'))]
        if [x['place'] for x in rules[f'eq{i}']['inputs']] != names:
            raise PathError('equations must consume the same x,y places and ordered coefficients')
    expected = {frozenset((f'eq{i}', name) for i in (1, 2)) for name in ('x', 'y')}
    actual = [frozenset((v['transition'], v['port']) for v in group) for group in source['must_share']]
    if len(actual) != 2 or set(actual) != expected:
        raise PathError('x and y must each bind both equations')
    rows = []
    for i in (1, 2):
        names = [f'{n}{i}' for n in ('p','q','r','c')]
        row = [coefficients[n] for n in names]
        polynomial = _polynomial(rules[f'eq{i}'], input_constants={n: coefficients[n] for n in names},
                                 coordinate_names=('x', 'y'))
        expected_polynomial = {power: val for power, val in zip(((2,0),(1,1),(0,2),(0,0)), row) if val}
        if polynomial != expected_polynomial:
            raise PathError('typed Forth formula differs from requested quadratic')
        rows.append(row)
    return {'schema': MODEL_SCHEMA, 'source_identity': source_id, 'source_model_sha256': digest,
            'coefficients': rows, 'domain': domain, 'variables': ['x', 'y'],
            'candidate_bounds': {n: list(variables[n]) for n in ('x','y')},
            'interpretation': 'unbounded real or complex mathematical lift; Forth candidate values are bounded integers'}


def solve_forth_bivariate(path, coefficients, *, domain='real', certificate=None):
    if domain not in ('real', 'complex'):
        return {'status': 'unsupported', 'reason': 'domain must be real or complex'}, 2
    if (not isinstance(coefficients, dict) or set(coefficients) != set(COEFFICIENTS) or
        any(type(coefficients[n]) is not int or abs(coefficients[n]) > 1000 for n in COEFFICIENTS)):
        return {'status': 'unsupported', 'reason': 'eight integer coefficients in [-1000,1000] are required'}, 2
    try:
        model = _source_model(Path(path).resolve(strict=True), coefficients, domain)
        family, u, v = _profile(model['coefficients'])
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, PathError) as error:
        return {'status': 'unsupported', 'reason': str(error)}, 2
    if certificate is None:
        branches = [] if domain == 'real' and (u < 0 or v < 0) else [(s,t) for s in _signs(u) for t in _signs(v)]
        certificate = {'schema': CERTIFICATE_SCHEMA, 'model_sha256': typed_model_digest(model), 'family': family,
                       'radicands': [_encode(u), _encode(v)], 'points': [_point(family,s,t) for s,t in branches]}
    verification, code = verify_bivariate(model, certificate)
    result = {'status': verification['status'], 'model': model, 'certificate': certificate,
              'verification': verification}
    if code == 0:
        # This downstream display is never used to validate the exact point.
        from fourthgraph.workflow.exact_decimal import format_coordinate
        result['solutions'] = [{'exact': point,
             'display': {k: format_coordinate(tuple(map(_rational, point[k])), (u,v)) for k in ('x','y')}}
             for point in certificate['points']]
    return result, code


def main(argv=None):
    parser = argparse.ArgumentParser(prog='4thgraph cpn solve-forth-bivariate', description=__doc__)
    parser.add_argument('source', type=Path)
    for name in COEFFICIENTS:
        parser.add_argument(name, type=int)
    parser.add_argument('--domain', choices=('real', 'complex'), default='real')
    parser.add_argument('--certificate', type=Path, help='validate a canonical exact certificate')
    args = parser.parse_args(argv)
    try:
        certificate = None if args.certificate is None else _json(_read(args.certificate, 64 * 1024))
        result, code = solve_forth_bivariate(args.source, {name:getattr(args,name) for name in COEFFICIENTS},
                                             domain=args.domain, certificate=certificate)
    except (OSError, ValueError, TypeError) as error:
        result, code = {'status':'rejected', 'reason':str(error)}, 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
