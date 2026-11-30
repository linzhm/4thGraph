"""Describe source-bound linear equations and check explicit Z or Q candidates.

The Q profile is a separately requested mathematical lift, not Forth Script
execution or a completeness proof. No solver or transaction is implemented.
"""
import argparse
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.compiler.source import CompileError
from fourthgraph.workflow.formula_constraints import _digest, check as check_integer, compile_model
from fourthgraph.workflow.logical_cpn import CPNError
from fourthgraph.workflow.path_verify import PathError, _json, _object, _read
from fourthgraph.workflow.semantic_cpn import SemanticError

SCHEMA = '4thgraph.bound-linear/1'
MAX_RATIONAL_COMPONENT_BITS = 4096


def _add(left, right, sign=1):
    coeff = dict(left[0])
    for name, value in right[0].items():
        coeff[name] = coeff.get(name, 0) + sign * value
        if coeff[name] == 0:
            del coeff[name]
    return coeff, left[1] + sign * right[1]


def _multiply(left, right):
    if left[0] and right[0]:
        raise PathError('formula is not affine after fixed parameter substitution')
    if right[0]:
        left, right = right, left
    factor = right[1]
    return {name: value * factor for name, value in left[0].items() if value * factor}, left[1] * factor


def _linear_rule(rule, params, variables):
    steps, inputs, ir = [], rule['inputs'], rule['ir']
    for index, step in enumerate(ir['steps']):
        op = step['op']
        if op == 'input':
            place = inputs[index]['place']
            value = ({}, params[place]) if place in params else ({place: 1}, 0)
        elif op == 'literal':
            value = ({}, step['literal'])
        elif op == 'int+':
            value = _add(steps[step['args'][0]], steps[step['args'][1]])
        elif op == 'int-':
            value = _add(steps[step['args'][0]], steps[step['args'][1]], -1)
        elif op == 'int*':
            value = _multiply(steps[step['args'][0]], steps[step['args'][1]])
        else:
            raise PathError(f'unsupported exact linear operation {op!r}')
        steps.append(value)
    coefficients, constant = steps[ir['returns'][0]]
    ordered = [{'place': name, 'integer': coefficients.get(name, 0)} for name in variables]
    return {'transition': rule['transition'], 'party': rule['party'], 'formula': rule['formula'],
            'source_sha256': rule['source_sha256'],
            'coefficients': ordered, 'constant': constant,
            'relation': 'sum(coefficients * variables) + constant = 0',
            'scaled_equation': {'numerator_terms': [{'place': entry['place'], 'coefficient': entry['integer']}
                                                    for entry in ordered],
                                'denominator_coefficient': constant, 'comparison': 'equals_zero'}}


def describe(spec_path, domain):
    if domain not in ('integer', 'rational'):
        raise PathError('expected integer or rational domain')
    source, _, variables, params, warnings = compile_model(spec_path)
    rows = [_linear_rule(rule, params, variables) for rule in source['rules']]
    semantics = ({'kind': 'bounded_integers',
                  'variables': [{'place': name, 'min_inclusive': bounds[0], 'max_inclusive': bounds[1]}
                                for name, bounds in variables.items()],
                  'execution': 'compiled Forth Script via development evaluator',
                  'range_enforcement': 'host only; predicate Script lacks input range guards'}
                 if domain == 'integer' else
                 {'kind': 'unbounded_rationals', 'variables': list(variables),
                  'execution': 'host exact scaled-integer checks; rational Script is not implemented',
                  'interpretation': 'explicit mathematical lift of the source-derived affine expressions; not the bounded integer Script domain',
                  'candidate_encoding': f'one positive common integer denominator; components at most {MAX_RATIONAL_COMPONENT_BITS} bits',
                  'completeness': 'not computed or certified'})
    linear = {'schema': SCHEMA, 'source_model_sha256': _digest(source), 'domain': semantics,
              'fixed_parameters': [{'place': key, 'integer': value} for key, value in params.items()],
              'rows': rows, 'composition': 'conjunction under one explicitly wired place assignment',
              'rational_scaling': {'denominator': 'D > 0',
                                   'equation': 'sum(integer_coefficient * numerator[place]) + constant * D = 0',
                                   'division_in_check': False, 'derived_from': 'source-bound affine rows'}}
    return source, linear, variables, params, warnings


def _component(value, label):
    if type(value) is not int or abs(value).bit_length() > MAX_RATIONAL_COMPONENT_BITS:
        raise PathError(f'{label} must be an integer with at most {MAX_RATIONAL_COMPONENT_BITS} bits')
    return value


def check(spec_path, candidate_path, domain, receipt_path=None):
    source, linear, variables, params, warnings = describe(spec_path, domain)
    if domain == 'integer':
        base, _ = check_integer(spec_path, candidate_path)
        if base['model_sha256'] != _digest(source):
            raise PathError('source model changed while compiling the linear view')
        candidate_sha256 = base['evidence']['candidate_sha256']
        rows_by_name = {row['transition']: row for row in linear['rows']}
        results = []
        for result in base['results']:
            row = rows_by_name[result['transition']]
            values = {entry['place']: entry['value'] for entry in result['arguments']}
            affine = row['constant'] + sum(c['integer'] * values.get(c['place'], 0) for c in row['coefficients'])
            if affine != result['residual']:
                raise PathError('source-derived affine row differs from compiled Forth Script result')
            results.append({**result, 'linear_residual': affine})
        execution = 'compiled Forth Script executed locally; semantic CPN read ports evaluated'
    else:
        raw = _read(candidate_path, 1024 * 1024)
        candidate = _object(_json(raw), ('denominator', 'numerators'))
        candidate_sha256 = sha256(raw).hexdigest()
        denominator = _component(candidate['denominator'], 'denominator')
        if denominator <= 0:
            raise PathError('rational common denominator must be strictly positive')
        values = _object(candidate['numerators'], tuple(variables))
        numerators = {name: _component(values[name], f'numerator {name}') for name in variables}
        results = []
        for row in linear['rows']:
            equation = row['scaled_equation']
            scaled = equation['denominator_coefficient'] * denominator + sum(
                term['coefficient'] * numerators[term['place']] for term in equation['numerator_terms'])
            results.append({'transition': row['transition'], 'party': row['party'],
                            'scaled_residual': scaled, 'accepted': scaled == 0,
                            'denominator': denominator, 'rational_script_executed': False})
        execution = 'host exact integer evaluation of source-derived scaled rows; rational Script not executed'
    evidence = {'schema': '4thgraph.linear-candidate-receipt/1', 'linear_model_sha256': _digest(linear),
                'candidate_sha256': candidate_sha256, 'result_sha256': _digest(results)}
    evidence['identity_sha256'] = _digest(evidence)
    report = {'status': 'accepted' if all(row['accepted'] for row in results) else 'rejected',
              'domain': domain, 'linear_model_sha256': _digest(linear), 'linear_model': linear,
              'source_model': source, 'results': results, 'evidence': evidence, 'wiring_warnings': warnings,
              'execution': execution, 'receipt_check': 'not_requested',
              'not_proven': ['solution-set completeness', 'WASM certificate or independent proof',
                             'chain consensus execution', 'authorization or privacy']}
    if domain == 'rational':
        report['candidate_values'] = {name: str(Fraction(value, denominator)) for name, value in numerators.items()}
    if receipt_path is not None:
        prior = _json(_read(receipt_path, 1024 * 1024))
        if (not isinstance(prior, dict) or prior.get('evidence') != evidence or prior.get('linear_model') != linear
                or prior.get('source_model') != source or prior.get('results') != results
                or prior.get('status') != report['status']):
            report['status'], report['receipt_check'] = 'evidence_mismatch', 'mismatch'
            return report, 2
        report['receipt_check'] = 'matched'
    return report, 0 if report['status'] == 'accepted' else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog='4thgraph cpn evaluate-linear', description=__doc__)
    parser.add_argument('spec', type=Path)
    parser.add_argument('candidate', nargs='?', type=Path)
    parser.add_argument('--domain', choices=('integer', 'rational'), required=True)
    parser.add_argument('--describe', action='store_true')
    parser.add_argument('--receipt', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.describe:
            if args.candidate is not None or args.receipt is not None:
                raise PathError('--describe does not accept a candidate or receipt')
            source, linear, _, _, warnings = describe(args.spec, args.domain)
            report, code = {'status': 'compiled', 'domain': args.domain, 'linear_model': linear,
                            'linear_model_sha256': _digest(linear), 'source_model': source,
                            'wiring_warnings': warnings, 'candidate': 'not_evaluated',
                            'scope': 'source-derived linear description; no solution-set completeness claim'}, 0
        else:
            if args.candidate is None:
                raise PathError('a candidate is required unless --describe is selected')
            report, code = check(args.spec, args.candidate, args.domain, args.receipt)
    except (PathError, CPNError, SemanticError, CompileError, OSError, ValueError, TypeError, KeyError, UnicodeError) as error:
        report, code = {'status': 'error', 'reason': str(error)}, 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return code
