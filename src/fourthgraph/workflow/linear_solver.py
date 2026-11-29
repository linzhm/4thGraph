"""Run the offline Forth Q solver, then independently verify its certificate.

The host adapts the source-bound model to the solver's wire format. It does
not calculate solutions, row operations, or decide their correctness.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile

from fourthgraph.compiler.source import CompileError
from fourthgraph.workflow.formula_constraints import _digest
from fourthgraph.workflow.forth_resources import read_forth_source
from fourthgraph.workflow.linear_certificate import CERT_SCHEMA, _hex_digest, _i64, verify
from fourthgraph.workflow.linear_constraints import describe
from fourthgraph.workflow.logical_cpn import CPNError
from fourthgraph.workflow.path_verify import PathError
from fourthgraph.workflow.semantic_cpn import SemanticError

KINDS = {1: 'unique', 2: 'empty', 3: 'affine'}
OPS = {1: 'swap', 2: 'scale', 3: 'add'}
FORTH_LIMITS = {1: 'Forth cell width is not 64 bits', 2: 'unsupported row count',
                3: 'input exceeds the matrix bound', 4: 'row-add factor exceeds the bound',
                5: 'intermediate row exceeds the matrix bound', 6: 'more than 32 row operations',
                7: 'rank-zero two-dimensional solution space is unsupported',
                8: 'reduced solution claim exceeds the bound'}


def _transcript(output, expected_rows, model_digest):
    """Decode the Forth wire format; the WASM checker validates its content."""
    fields = output.split()
    if len(fields) < 3 or fields[0] != 'SOLVER1':
        raise PathError('unexpected Forth solver output')
    try:
        data = [int(item) for item in fields[1:]]
    except ValueError as error:
        raise PathError('non-integer Forth solver output') from error
    if data[0] == 0 and len(data) == 2:
        return None, data[1]
    if data[0] != 1 or len(data) < 9:
        raise PathError('malformed Forth solver header')
    _, count, kind, denominator, nx, ny, dx, dy, op_count = data[:9]
    if count != expected_rows or kind not in KINDS or not 0 <= op_count <= 32:
        raise PathError('unsupported Forth solver transcript shape')
    if len(data) != 9 + count * 3 + op_count * 4:
        raise PathError('malformed Forth solver transcript length')
    cursor = 9
    rows = []
    for _ in range(count):
        rows.append(data[cursor:cursor + 3])
        cursor += 3
    operations = []
    for _ in range(op_count):
        tag, target, source, factor = data[cursor:cursor + 4]
        cursor += 4
        if tag not in OPS:
            raise PathError('unsupported Forth solver operation')
        operations.append({'op': OPS[tag], 'target': target, 'source': source, 'factor': factor})
    return {'schema': CERT_SCHEMA, 'model_sha256': model_digest, 'operations': operations,
            'claim': {'kind': KINDS[kind], 'denominator': denominator,
                      'point': [nx, ny], 'direction': [dx, dy]}, 'final_rows': rows}, None


def solve(spec_path, expected_model, *, gforth='gforth', checker_sha256=None,
          certificate_out=None, domain='rational'):
    _hex_digest(expected_model, 'independently expected model digest')
    if domain != 'rational':
        return {'status': 'unsupported', 'reason': 'only the rational Q profile is implemented'}, 2
    source, linear, _, _, warnings = describe(spec_path, 'rational')
    model_digest = _digest(linear)
    if model_digest != expected_model:
        raise PathError('compiled Forth/CPN instance differs from independently expected model digest')
    variables, rows = linear['domain']['variables'], linear['rows']
    if len(variables) != 2 or not 1 <= len(rows) <= 2:
        return {'status': 'unsupported', 'reason': 'requires two variables and one or two equations',
                'model_sha256': model_digest}, 2
    inputs = []
    for row in rows:
        coefficients = row['coefficients']
        if [part['place'] for part in coefficients] != variables:
            raise PathError('compiled row variable order differs from the bound graph')
        inputs.append([_i64(coefficients[0]['integer'], 'coefficient'),
                       _i64(coefficients[1]['integer'], 'coefficient'),
                       _i64(row['constant'], 'constant')])
    padded = inputs + ([[0, 0, 0]] if len(inputs) == 1 else [])
    args = [len(inputs), *padded[0], *padded[1]]
    invocation = ' '.join(str(item) for item in args) + ' solve bye'
    solver_raw = read_forth_source('Solver.fth')
    solver_digest = sha256(solver_raw).hexdigest()
    with tempfile.TemporaryDirectory(prefix='4thgraph-forth-solver-') as directory:
        snapshot = Path(directory) / 'Solver.fth'
        snapshot.write_bytes(solver_raw)
        try:
            run = subprocess.run([gforth, str(snapshot), '-e', invocation], text=True,
                                 capture_output=True, timeout=10, check=False)
        except subprocess.TimeoutExpired as error:
            raise PathError('Forth solver exceeded its execution timeout') from error
    if run.returncode:
        raise PathError(f'Forth solver failed ({run.returncode}): {run.stderr.strip()[:1000]}')
    certificate, failure = _transcript(run.stdout, len(rows), model_digest)
    metadata = {'model_sha256': model_digest, 'source_model_sha256': _digest(source),
                'variable_order': variables, 'input_rows': inputs, 'wiring_warnings': warnings,
                'solver': {'backend': 'gforth', 'source_sha256': solver_digest,
                           'execution': 'offline Forth', 'transcript': run.stdout.strip()}}
    if failure is not None:
        return {'status': 'unsupported', 'reason': FORTH_LIMITS.get(failure, 'unknown Forth solver profile limit'),
                'forth_reason_code': failure, **metadata}, 2
    with tempfile.TemporaryDirectory(prefix='4thgraph-linear-') as directory:
        certificate_path = Path(directory) / 'certificate.json'
        certificate_path.write_text(json.dumps(certificate, sort_keys=True) + '\n', encoding='utf-8')
        verification, code = verify(spec_path, certificate_path, expected_model,
                                    checker_sha256=checker_sha256)
    if code == 0 and certificate_out is not None:
        # Never replace a source, approved model, or other existing user file.
        with Path(certificate_out).open('x', encoding='utf-8', newline='\n') as output:
            output.write(json.dumps(certificate, indent=2, sort_keys=True) + '\n')
    return {'status': 'solution_verified' if code == 0 else 'certificate_rejected',
            **metadata, 'certificate': certificate, 'verification': verification}, code


def main(argv=None):
    parser = argparse.ArgumentParser(prog='4thgraph cpn solve-linear', description=__doc__)
    parser.add_argument('spec', type=Path, help='source-bound Forth/CPN instance')
    parser.add_argument('--expected-model-sha256', required=True, help='independently approved Q model digest')
    parser.add_argument('--gforth', default='gforth', help='local Gforth executable')
    parser.add_argument('--checker-sha256', help='optional approved compiled WASM checker digest')
    parser.add_argument('--certificate-out', type=Path, help='write the certificate after WASM accepts it')
    parser.add_argument('--domain', choices=('rational', 'integer'), default='rational')
    args = parser.parse_args(argv)
    try:
        report, code = solve(args.spec, args.expected_model_sha256, gforth=args.gforth,
                             checker_sha256=args.checker_sha256, certificate_out=args.certificate_out,
                             domain=args.domain)
    except (PathError, CPNError, SemanticError, CompileError, OSError, ImportError, ValueError,
            TypeError, KeyError, UnicodeError, RuntimeError) as error:
        report, code = {'status': 'error', 'reason': str(error), 'domain': 'Q'}, 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return code
