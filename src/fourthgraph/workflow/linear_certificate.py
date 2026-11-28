"""Verify fixed, source-bound Q linear completeness certificates in WASM.

Python compiles the independently supplied Forth/CPN spec and serializes data;
all certificate row operations and classification run in the isolated module.
This bounded profile does not prove bounded-Z completeness or create solutions.
"""
import argparse
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import re
import struct

from fourthgraph.compiler.source import CompileError
from fourthgraph.workflow.formula_constraints import _digest
from fourthgraph.workflow.linear_constraints import check as check_candidate, describe
from fourthgraph.workflow.linear_certificate_wasm import WAT
from fourthgraph.workflow.logical_cpn import CPNError
from fourthgraph.workflow.path_verify import PathError, _array, _json, _object, _read
from fourthgraph.workflow.semantic_cpn import Marking, Net, Place, SemanticError, Token

CERT_SCHEMA = '4thgraph.linear-q-certificate/1'
CODES = {1: 'unique', 2: 'empty', 3: 'affine'}
ERRORS = {-1: 'unsupported_wire_or_profile', -2: 'certificate_model_mismatch',
          -3: 'invalid_or_noninvertible_row_operation', -4: 'invalid_classification_claim',
          -5: 'exact_arithmetic_bound_exceeded', -6: 'replayed_final_rows_mismatch'}


def _i64(value, label):
    if type(value) is not int or not -(1 << 63) <= value < (1 << 63):
        raise PathError(f'{label} must be a signed 64-bit integer')
    return value


def _hex_digest(value, label):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value):
        raise PathError(f'{label} must be lowercase SHA-256 hex')
    return bytes.fromhex(value)


def _candidate_cpn(candidate_state, proof_state):
    # Two independent facts; neither place implies the other. This is a local
    # marking describing validation results, not transaction/consensus proof.
    net = Net((Place('candidate_valid', 'value', 'route'), Place('q_completeness_verified', 'value', 'route')), ())
    tokens = [Token('certificate-result', 'q_completeness_verified', int(proof_state))]
    if candidate_state is not None:
        tokens.append(Token('candidate-result', 'candidate_valid', int(candidate_state)))
    marking = Marking(tuple(tokens))
    return {'graph': net.describe(), 'marking': [{'place': t.place, 'value': t.value} for t in marking.tokens],
            'scope': 'local CPN evidence facts; no implication between validity and completeness'}


def _encode(linear, approved_hash, certificate):
    _object(certificate, ('schema', 'model_sha256', 'operations', 'claim', 'final_rows'))
    if certificate['schema'] != CERT_SCHEMA:
        raise PathError('unsupported certificate schema')
    certificate_hash = _hex_digest(certificate['model_sha256'], 'certificate model digest')
    variables = linear['domain']['variables']
    rows = linear['rows']
    if len(variables) != 2 or not 1 <= len(rows) <= 2:
        raise PathError('WASM profile supports exactly two variables and one or two equations')
    claim = _object(certificate['claim'], ('kind', 'denominator', 'point', 'direction'))
    if not isinstance(claim['kind'], str):
        raise PathError('claim kind must be a string')
    point, direction = _array(claim['point']), _array(claim['direction'])
    if len(point) != 2 or len(direction) != 2:
        raise PathError('claim point and direction must each contain two integers')
    operations = _array(certificate['operations'])
    if len(operations) > 32:
        raise PathError('WASM profile supports at most 32 row operations')
    final_rows = _array(certificate['final_rows'])
    if len(final_rows) != len(rows) or any(not isinstance(row, list) or len(row) != 3 for row in final_rows):
        raise PathError('certificate final matrix must match the declared matrix shape')
    data = bytearray(159 * 8)
    def put(index, value, label):
        struct.pack_into('<q', data, index * 8, _i64(value, label))
    for index, val in enumerate((1, 1, 2, len(rows), len(operations),
                                 {'unique': 1, 'empty': 2, 'affine': 3}.get(claim['kind'], 0),
                                 claim['denominator'], *point, *direction)):
        put(index, val, 'header or claim')
    data[11*8:15*8], data[15*8:19*8] = approved_hash, certificate_hash
    for index, row in enumerate(rows):
        coefficients = row['coefficients']
        if [part['place'] for part in coefficients] != variables:
            raise PathError('compiled row variable order differs from the bound graph')
        # No equation solving or certificate acceptance occurs in Python.
        for col, value in enumerate((coefficients[0]['integer'], coefficients[1]['integer'], row['constant'])):
            put(19 + index*3 + col, value, 'source-derived coefficient')
    for index, operation in enumerate(operations):
        _object(operation, ('op', 'target', 'source', 'factor'))
        if not isinstance(operation['op'], str):
            raise PathError('operation name must be a string')
        tag = {'swap': 1, 'scale': 2, 'add': 3}.get(operation['op'], 0)
        for col, value in enumerate((tag, operation['target'], operation['source'], operation['factor'])):
            put(25 + index*4 + col, value, 'row operation')
    for index, row in enumerate(final_rows):
        for col, value in enumerate(row):
            put(153 + index*3 + col, value, 'claimed final matrix')
    return data


def _run_wasm(data, pinned_checker=None):
    try:
        import wasmtime
    except ImportError as error:
        raise PathError('install Python WASM dependency: pip install -r tools/requirements-linear-wasm.txt') from error
    binary = bytes(wasmtime.wat2wasm(WAT))
    digest = sha256(binary).hexdigest()
    if pinned_checker is not None:
        _hex_digest(pinned_checker, 'checker digest')
        if digest != pinned_checker:
            raise PathError('locally approved WASM checker digest differs from the compiled module')
    config = wasmtime.Config()
    config.consume_fuel = True
    engine = wasmtime.Engine(config)
    module = wasmtime.Module(engine, binary)
    if module.imports:
        raise PathError('checker module unexpectedly imports host capabilities')
    store = wasmtime.Store(engine)
    store.set_fuel(1_000_000)
    try:
        instance = wasmtime.Instance(store, module, [])
        memory = instance.exports(store)['memory']
        memory.write(store, data, 0)
        result = instance.exports(store)['verify'](store)
        matrix_bytes = bytes(memory.read(store, 152, 200))
    except (wasmtime.Trap, wasmtime.WasmtimeError) as error:
        raise PathError(f'WASM checker trapped or exhausted its budget: {error}') from error
    matrix = [list(struct.unpack_from('<qqq', matrix_bytes, index*24)) for index in range(2)]
    return result, matrix, {'backend': 'wasmtime', 'version': version('wasmtime'),
                            'wasm_sha256': digest, 'wat_sha256': sha256(WAT.encode()).hexdigest(),
                            'host_imports': 0, 'memory_pages': 1}


def verify(spec_path, certificate_path, expected_model, *, candidate_path=None, checker_sha256=None):
    approved = _hex_digest(expected_model, 'independently expected model digest')
    source, linear, _, _, warnings = describe(spec_path, 'rational')
    actual_model = _digest(linear)
    if actual_model != expected_model:
        raise PathError('compiled Forth/CPN instance differs from independently expected model digest')
    raw = _read(certificate_path, 1024 * 1024)
    certificate = _json(raw)
    data = _encode(linear, approved, certificate)
    code, matrix, engine = _run_wasm(data, checker_sha256)
    verified = code in CODES
    result = {'status': 'verified' if verified else 'rejected',
              'classification': CODES.get(code), 'wasm_code': code,
              'reason': None if verified else ERRORS.get(code, 'unknown_wasm_result'),
              'domain': 'Q', 'checker': engine, 'expected_model_sha256': expected_model,
              'source_model_sha256': _digest(source), 'certificate_sha256': sha256(raw).hexdigest(),
              'replayed_rows': matrix[:len(linear['rows'])],
              'replayed_rows_status': 'verified' if verified else 'partial_or_rejected',
              'limits': {'variables': 2, 'rows': '1..2', 'operations': '0..32',
                         'matrix_and_claim_abs_max': 1000000, 'add_factor_abs_max': 1000,
                         'scale_factors': [-1, 1], 'affine_rank': 1},
              'claim': certificate['claim'] if verified else None}
    candidate = {'status': 'not_requested', 'backend': 'host Q candidate check', 'evidence': None}
    candidate_fact = None
    if candidate_path is not None:
        try:
            verdict, _ = check_candidate(spec_path, candidate_path, 'rational')
            if verdict['linear_model_sha256'] != actual_model:
                raise PathError('source model changed during candidate check')
            candidate_fact = verdict['status'] == 'accepted'
            candidate = {'status': 'valid' if candidate_fact else 'invalid',
                         'backend': 'host Q candidate check', 'evidence': verdict['evidence'],
                         'results': verdict['results']}
        except (PathError, CPNError, SemanticError, CompileError, OSError, ValueError, TypeError, KeyError, UnicodeError) as error:
            candidate = {'status': 'error', 'backend': 'host Q candidate check', 'reason': str(error), 'evidence': None}
    report = {'status': 'certificate_verified' if verified else 'certificate_rejected', 'domain': 'Q',
              'candidate_check': candidate, 'completeness_check': result,
              'cpn_evidence': _candidate_cpn(candidate_fact, verified),
              'wiring_warnings': warnings,
              'scope': 'bounded-certificate verifier for unbounded Q solution sets; candidate check is separate',
              'not_proven': ['bounded integer solution-set completeness', 'chain consensus execution',
                             'ordinary holder authorization', 'privacy or signed model approval']}
    return report, 0 if verified else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog='4thgraph cpn verify-linear-certificate', description=__doc__)
    parser.add_argument('spec', type=Path, help='locally selected Forth and CPN instance')
    parser.add_argument('certificate', type=Path, help='untrusted certificate; it cannot supply the system')
    parser.add_argument('--expected-model-sha256', required=True, help='independently approved Q model digest')
    parser.add_argument('--checker-sha256', help='optional locally approved compiled WASM checker digest')
    parser.add_argument('--candidate', type=Path, help='separate Q candidate check; not used to verify the certificate')
    parser.add_argument('--domain', choices=('rational', 'integer'), default='rational')
    args = parser.parse_args(argv)
    try:
        if args.domain != 'rational':
            raise PathError('bounded integer completeness is not implemented by this Q verifier')
        report, code = verify(args.spec, args.certificate, args.expected_model_sha256,
                              candidate_path=args.candidate, checker_sha256=args.checker_sha256)
    except (PathError, CPNError, SemanticError, CompileError, OSError, ImportError, ValueError, TypeError, KeyError, UnicodeError, RuntimeError) as error:
        report, code = {'status': 'error', 'reason': str(error), 'domain': 'Q'}, 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return code
