"""Source-bound, explicitly lifted monic quadratic relations over C or R.

This narrowly scoped adapter normalizes the existing typed Forth formula IR.
It neither solves equations nor asserts completeness. Candidate execution runs
the original source in Gforth and cross-checks the development Script evaluator;
neither is Bitcoin consensus execution.
"""
import argparse
import json
import os
from pathlib import Path

from fourthgraph.compiler.source import CompileError
from fourthgraph.workflow.formula_constraints import _digest, check as check_formulas, compile_model
from fourthgraph.workflow.logical_cpn import CPNError
from fourthgraph.workflow.path_verify import PathError, _json, _object, _read
from fourthgraph.workflow.semantic_cpn import SemanticError

SCHEMA = '4thgraph.gaussian-quadratic/1'
MAX_COEFFICIENT = 1_000_000


def _polynomial(rule, *, coefficient_limit=MAX_COEFFICIENT, input_constants=None,
                coordinate_names=('z_re', 'z_im')):
    """Interpret exact polynomial IR in x,y; reject degrees outside profile."""
    input_constants = {} if input_constants is None else input_constants
    rows = []
    for index, step in enumerate(rule['ir']['steps']):
        op, args = step['op'], step['args']
        if op == 'input':
            place = rule['inputs'][index]['place']
            if place in input_constants:
                constant = input_constants[place]
                if type(constant) is not int:
                    raise PathError('polynomial input constant must be an integer')
                value = {(0, 0): constant}
            elif place not in coordinate_names:
                raise PathError('complex quadratic rule has an unsupported input place')
            else:
                value = {(1, 0) if place == coordinate_names[0] else (0, 1): 1}
        elif op == 'literal':
            if type(step['literal']) is not int:
                raise PathError('coefficient literal must be an integer')
            value = {(0, 0): step['literal']}
        elif op in ('int+', 'int-', 'int*'):
            left, right = (rows[i] for i in args)
            value = {}
            if op == 'int*':
                for (ax, ay), a in left.items():
                    for (bx, by), b in right.items():
                        power = (ax + bx, ay + by)
                        if sum(power) > 2 and a and b:
                            raise PathError('polynomial degree exceeds the quadratic profile')
                        value[power] = value.get(power, 0) + a * b
            else:
                value.update(left)
                for power, coefficient in right.items():
                    value[power] = value.get(power, 0) + (coefficient if op == 'int+' else -coefficient)
        else:
            raise PathError(f'unsupported complex polynomial operation {op!r}')
        value = {power: coefficient for power, coefficient in value.items() if coefficient}
        if any(abs(coefficient) > coefficient_limit for coefficient in value.values()):
            raise PathError('polynomial coefficient exceeds the supported bound')
        rows.append(value)
    return rows[rule['ir']['returns'][0]]


def _coefficients(real, imag):
    """Require P(x+iy)=Re+i Im for a monic Gaussian-integer quadratic."""
    b_re, b_im = real.get((1, 0), 0), imag.get((1, 0), 0)
    c_re, c_im = real.get((0, 0), 0), imag.get((0, 0), 0)
    want_real = {(2, 0): 1, (0, 2): -1, (1, 0): b_re, (0, 1): -b_im, (0, 0): c_re}
    want_imag = {(1, 1): 2, (1, 0): b_im, (0, 1): b_re, (0, 0): c_im}
    if real != {k: v for k, v in want_real.items() if v} or imag != {k: v for k, v in want_imag.items() if v}:
        raise PathError('component formulas do not describe one monic complex quadratic')
    return [[1, 0], [b_re, b_im], [c_re, c_im]]


def describe(spec_path, domain, *, coefficient_limit=MAX_COEFFICIENT):
    if domain not in ('complex', 'real'):
        raise PathError('domain must be complex or real')
    if type(coefficient_limit) is not int or not MAX_COEFFICIENT <= coefficient_limit <= (1 << 120):
        raise PathError('unsupported quadratic normalization coefficient bound')
    source, _, variables, parameters, warnings = compile_model(spec_path)
    if list(variables) != ['z_re', 'z_im'] or parameters:
        raise PathError('this profile requires exactly z_re,z_im and no parameter places')
    if warnings:
        raise PathError('ambiguous place wiring is unsupported')
    grouped = {}
    for row in source['rules']:
        party = row['party']
        if party not in ('A', 'B'):
            raise PathError('this profile supports only A and optional B rules')
        if [(p['port'], p['place']) for p in row['inputs']] != [('re', 'z_re'), ('im', 'z_im')]:
            raise PathError('each component must read the same ordered z_re,z_im places')
        expected_real, expected_imag = party.lower() + '_real', party.lower() + '_imag'
        if row['transition'] == expected_real:
            component = 'real'
        elif row['transition'] == expected_imag:
            component = 'imag'
        else:
            raise PathError('unexpected component transition name')
        parts = grouped.setdefault(party, {})
        if component in parts:
            raise PathError('duplicate quadratic component')
        parts[component] = row
    if set(grouped) not in ({'A'}, {'A', 'B'}):
        raise PathError('requires A and optionally B')
    all_rows = [row for pair in grouped.values() for row in pair.values()]
    for port in ('re', 'im'):
        endpoints = {(row['transition'], port) for row in all_rows}
        matches = []
        for group in source['must_share']:
            members = {(item['transition'], item['port']) for item in group}
            if members == endpoints:
                matches.append(group)
        if len(endpoints) < 2 or len(matches) != 1:
            raise PathError(f'must_share must explicitly bind every {port} component port')
    if len(source['must_share']) != 2:
        raise PathError('must_share must contain precisely the re and im groups')
    rules = []
    for party in sorted(grouped):
        parts = grouped[party]
        if set(parts) != {'real', 'imag'}:
            raise PathError('each complex equation requires real and imaginary components')
        real, imag = parts['real'], parts['imag']
        if real['source'] != imag['source'] or real['source_sha256'] != imag['source_sha256']:
            raise PathError('component formulas must come from the same source file')
        rules.append({'name': party, 'coefficients': _coefficients(
                          _polynomial(real, coefficient_limit=coefficient_limit),
                          _polynomial(imag, coefficient_limit=coefficient_limit)),
                      'source_sha256': real['source_sha256'],
                      'component_transitions': {'real': real['transition'], 'imag': imag['transition']}})
    if len(rules) == 2 and (grouped['A']['real']['source'] == grouped['B']['real']['source']
                            or rules[0]['source_sha256'] == rules[1]['source_sha256']):
        raise PathError('A and B require independently compiled distinct source files')
    model = {'schema': SCHEMA, 'domain': domain, 'variable': 'z',
             'source_model_sha256': _digest(source), 'rules': rules,
             'witness_encoding': {'kind': 'bounded_gaussian_integer',
                                  'real_place': 'z_re', 'imaginary_place': 'z_im',
                                  'real_bounds_inclusive': list(variables['z_re']),
                                  'imaginary_bounds_inclusive': list(variables['z_im'])},
             'domain_semantics': 'unbounded mathematical complex numbers' if domain == 'complex' else 'unbounded mathematical real numbers',
             'interpretation': 'mathematical lift of the paired source formula polynomials; bounded integer witness is a separate interface'}
    return source, model, variables, warnings


def check(spec_path, candidate_path, domain, *, gforth=None):
    source, model, variables, warnings = describe(spec_path, domain)
    raw = _read(candidate_path, 1024 * 1024)
    candidate = _object(_json(raw), ('values',))
    values = _object(candidate['values'], ('z_re', 'z_im'))
    identity = {'model_sha256': _digest(model), 'model': model, 'candidate': values,
                'wiring_warnings': warnings}
    for name in ('z_re', 'z_im'):
        value = values[name]
        low, high = variables[name]
        if type(value) is not int or not low <= value <= high:
            return {'status': 'unsupported', 'reason': f'{name}: witness is not a supported bounded integer component',
                    'execution': 'not_run', **identity}, 2
    if domain == 'real' and values['z_im'] != 0:
        return {'status': 'rejected', 'reason': 'nonzero imaginary component is outside the real domain',
                'execution': 'not_run', **identity}, 1
    report, code = check_formulas(spec_path, candidate_path)
    if report['model_sha256'] != _digest(source):
        raise PathError('source model changed during candidate execution')
    from fourthgraph.workflow.complex_gforth import gforth_check
    forth = gforth_check(spec_path, values, source, gforth=gforth or os.environ.get('GFORTH', 'gforth'))
    actual = [(r['transition'], r['residual']) for r in forth['results']]
    expected = [(r['transition'], r['residual']) for r in report['results']]
    if actual != expected:
        raise PathError('Gforth residuals differ from compiled Script execution')
    return {'status': report['status'], **identity, 'results': report['results'],
            'assertion_mapping': report['assertion_mapping'],
            'execution': 'original Forth source executed by Gforth and compared with the development Script evaluator',
            'forth_execution': forth,
            'not_proven': ['complex or real solution-set completeness', 'Bitcoin consensus execution',
                           'private witness or transaction authorization']}, code


def main(argv=None):
    parser = argparse.ArgumentParser(prog='4thgraph cpn evaluate-complex-quadratic', description=__doc__)
    parser.add_argument('spec', type=Path)
    parser.add_argument('candidate', type=Path, nargs='?')
    parser.add_argument('--domain', choices=('complex', 'real'), required=True)
    parser.add_argument('--describe', action='store_true')
    parser.add_argument('--gforth', help='local Gforth executable (defaults to GFORTH or gforth)')
    args = parser.parse_args(argv)
    try:
        if args.describe:
            if args.candidate is not None:
                raise PathError('--describe does not accept a candidate')
            _, model, _, warnings = describe(args.spec, args.domain)
            report, code = {'status': 'compiled', 'model_sha256': _digest(model), 'model': model,
                            'wiring_warnings': warnings, 'candidate': 'not_evaluated'}, 0
        else:
            if args.candidate is None:
                raise PathError('a candidate is required unless --describe is selected')
            report, code = check(args.spec, args.candidate, args.domain, gforth=args.gforth)
    except (PathError, CPNError, SemanticError, CompileError, OSError, ValueError, TypeError, KeyError, UnicodeError) as error:
        report, code = {'status': 'error', 'reason': str(error)}, 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return code
