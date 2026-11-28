"""Run the fixed K=2^40 double-cell Forth reference, without a host solver.

This is an offline reference for a single experiment.  It does not execute the
typed formula source compiled to Script, establish source equivalence, or
provide a general wide-integer library.  Gforth is not a sandbox.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from fourthgraph.workflow.path_verify import PathError, _read

K = 1 << 40
SOURCE = (Path(__file__).resolve().parents[3] /
          'projects/workflow-examples/joint-complex-quadratic-wide/wide-reference.fth')
TRANSITIONS = ('a_real', 'a_imag', 'b_real', 'b_imag')
DECIMAL = re.compile(r'-?[0-9]+\Z')


def evaluate(x, y, *, gforth=None):
    """Execute four bounded residuals in native double-cell Forth.

    Python validates input/decodes output; all residual arithmetic runs in
    the source executed by Gforth.  Snapshots keep measured bytes and the
    executed source identical even if the file changes during the run.
    """
    if any(type(value) is not int or not -K <= value <= K for value in (x, y)):
        raise PathError('unsupported: component must be an integer in [-2^40,2^40]')
    raw = _read(SOURCE, 1024 * 1024)
    digest = sha256(raw).hexdigest()
    with TemporaryDirectory(prefix='4thgraph-wide-forth-') as directory:
        snapshot = Path(directory) / 'wide-reference.fth'
        snapshot.write_bytes(raw)
        expression = f'{x} {y} wide-evaluate bye'
        try:
            proc = subprocess.run([gforth or os.environ.get('GFORTH', 'gforth'), str(snapshot), '-e', expression],
                                  text=True, capture_output=True, timeout=10, check=False)
        except subprocess.TimeoutExpired as error:
            raise PathError('wide Forth execution timed out') from error
        except OSError as error:
            raise PathError(f'cannot run Gforth: {error}') from error
    if proc.returncode:
        raise PathError(f'wide Forth execution failed: {proc.stderr.strip()[:1000]}')
    fields = proc.stdout.split()
    if len(fields) != 5 or fields[0] != 'WIDE-RESIDUALS/1' or any(not DECIMAL.fullmatch(v) for v in fields[1:]):
        raise PathError('malformed wide Forth transcript')
    residuals = [int(value) for value in fields[1:]]
    return {'status': 'executed', 'backend': 'gforth-double-cell',
            'candidate': {'z_re': x, 'z_im': y},
            'results': [{'transition': name, 'residual': value}
                        for name, value in zip(TRANSITIONS, residuals, strict=True)],
            'source_sha256': digest, 'transcript': proc.stdout.strip(),
            'scope': 'fixed separate Forth reference, signed 128-bit double cells, bounded inputs; not a Script lock'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('real', type=int)
    parser.add_argument('imag', type=int)
    parser.add_argument('--gforth', help='local Gforth executable')
    args = parser.parse_args(argv)
    try:
        report, code = evaluate(args.real, args.imag, gforth=args.gforth), 0
    except (PathError, OSError, ValueError, TypeError, UnicodeError) as error:
        report, code = {'status': 'unsupported' if 'unsupported:' in str(error) else 'error', 'reason': str(error)}, 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
