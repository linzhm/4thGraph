"""Execute the same narrow complex formula sources directly in Gforth.

Gforth is a host interpreter, not a sandbox. This adapter accepts only the
small arithmetic declaration profile below; it does not implement a general
4thGraph interpreter or compute any residuals in Python.
"""
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from fourthgraph.compiler.source import Tokens
from fourthgraph.workflow.formula_constraints import _digest, compile_model
from fourthgraph.workflow.forth_resources import read_forth_source
from fourthgraph.workflow.path_verify import PathError, _read

WORDS = {'a-real', 'a-imag', 'b-real', 'b-imag'}
DECIMAL = re.compile(r'-?[0-9]+\Z')
NAME = re.compile(r'[a-z][a-z0-9_-]*\Z')
I64_MIN, I64_MAX = -(1 << 63), (1 << 63) - 1


def _source_profile(raw, expected_words):
    """Reject declarations outside the reviewed, directly loadable subset.

    Tokenization uses the source compiler's comment rules. No formula is
    rewritten or evaluated here: Gforth loads the original byte snapshot.
    """
    tokens = list(Tokens(raw.decode('utf-8')))
    pos, found = 0, set()
    while pos < len(tokens):
        token = tokens[pos]
        if token.name == 'range:':
            declaration = tokens[pos:pos + 6]
            if (len(declaration) != 6 or len({t.line for t in declaration}) != 1
                    or not NAME.fullmatch(declaration[1].name) or declaration[2].name != 'script-int'
                    or not all(DECIMAL.fullmatch(t.name) for t in declaration[3:5])
                    or declaration[5].name != ';'):
                raise PathError('Gforth profile needs a one-line integer range declaration')
            pos += 6
            continue
        if token.name != 'formula:' or pos + 5 >= len(tokens):
            raise PathError('Gforth profile permits only range: and formula: declarations')
        head = tokens[pos:pos + 6]
        name = head[1].name
        if (len({head[0].line, head[1].line}) != 1 or len({t.line for t in head[2:]}) != 1
                or name not in expected_words or name in found
                or [t.name for t in head[2:]] != ['{:', 're', 'im', ':}']):
            raise PathError('Gforth profile requires unique approved two-input formula words')
        found.add(name)
        pos += 6
        while pos < len(tokens) and tokens[pos].name != ';':
            word = tokens[pos].name
            if word not in ('re', 'im', 'int+', 'int-', 'int*'):
                if not DECIMAL.fullmatch(word) or not I64_MIN <= int(word) <= I64_MAX:
                    raise PathError('unsupported Gforth formula body token')
            pos += 1
        if pos == len(tokens):
            raise PathError('unterminated Gforth formula')
        pos += 1
    if found != set(expected_words):
        raise PathError('Gforth source words do not match the source-bound CPN')


def gforth_check(spec_path, candidate_values, model, *, gforth='gforth'):
    """Execute a verified source snapshot on Gforth and return raw residuals."""
    if not isinstance(candidate_values, dict) or set(candidate_values) != {'z_re', 'z_im'}:
        raise PathError('Gforth candidate requires exactly z_re and z_im')
    if any(type(value) is not int or not I64_MIN <= value <= I64_MAX for value in candidate_values.values()):
        raise PathError('Gforth candidate components must be signed 64-bit integers')
    checked, _, variables, parameters, _ = compile_model(spec_path)
    if _digest(checked) != _digest(model):
        raise PathError('source-bound CPN changed before Gforth execution')
    if list(variables) != ['z_re', 'z_im'] or parameters:
        raise PathError('Gforth profile requires exactly two component places and no parameters')
    for name, value in candidate_values.items():
        low, high = variables[name]
        if not low <= value <= high:
            raise PathError(f'{name}: candidate outside the declared Forth/CPN component range')
    rules = model['rules']
    names = [rule['formula'] for rule in rules]
    if not names or len(set(names)) != len(names) or any(name not in WORDS for name in names):
        raise PathError('unsupported or duplicated Gforth formula word')
    for rule in rules:
        if [item['place'] for item in rule['inputs']] != ['z_re', 'z_im']:
            raise PathError('Gforth formula inputs must use the same ordered complex value')
        for step in rule['ir']['steps']:
            low, high = step['bounds_inclusive']
            if not I64_MIN <= low <= high <= I64_MAX:
                raise PathError('formula arithmetic exceeds Gforth signed 64-bit bounds')
    sources = defaultdict(list)
    for rule in rules:
        sources[rule['source']].append(rule)
    root = Path(spec_path).resolve().parent
    snapshots = []
    for relative, group in sources.items():
        path = (root / relative).resolve(strict=True)
        if not path.is_relative_to(root):
            raise PathError('Gforth source leaves the spec directory')
        raw = _read(path, 1024 * 1024)
        digest = sha256(raw).hexdigest()
        if any(rule['source_sha256'] != digest for rule in group):
            raise PathError('Forth source changed before Gforth execution')
        _source_profile(raw, [rule['formula'] for rule in group])
        snapshots.append((relative, raw, digest))
    shim_raw = read_forth_source('complex_formula_host.fth')
    shim_digest = sha256(shim_raw).hexdigest()
    with TemporaryDirectory(prefix='4thgraph-complex-forth-') as directory:
        shim = Path(directory) / 'complex_formula_host.fth'
        shim.write_bytes(shim_raw)
        paths = []
        for index, (_, raw, _) in enumerate(snapshots):
            path = Path(directory) / f'source-{index}.fth'
            path.write_bytes(raw)
            paths.append(str(path))
        arguments = ' '.join(f"{candidate_values['z_re']} {candidate_values['z_im']} {name} ." for name in names)
        expression = '." GFORTH-COMPLEX/1 " ' + arguments + ' cr bye'
        try:
            proc = subprocess.run([gforth, str(shim), *paths, '-e', expression], text=True,
                                  capture_output=True, timeout=10, check=False)
        except subprocess.TimeoutExpired as error:
            raise PathError('Gforth complex formula execution timed out') from error
        except OSError as error:
            raise PathError(f'cannot run Gforth: {error}') from error
    if proc.returncode:
        raise PathError(f'Gforth complex formula execution failed: {proc.stderr.strip()[:1000]}')
    parts = proc.stdout.split()
    if len(parts) != len(rules) + 1 or not parts or parts[0] != 'GFORTH-COMPLEX/1':
        raise PathError('malformed Gforth complex formula transcript')
    try:
        residuals = [int(item) for item in parts[1:]]
    except ValueError as error:
        raise PathError('non-integer Gforth complex formula result') from error
    after, _, _, _, _ = compile_model(spec_path)
    if _digest(after) != _digest(model):
        raise PathError('source-bound CPN changed during Gforth execution')
    return {'status': 'executed', 'backend': 'gforth', 'candidate': dict(candidate_values),
            'source_model_sha256': _digest(model), 'shim_sha256': shim_digest,
            'sources': [{'path': relative, 'sha256': digest} for relative, _, digest in snapshots],
            'results': [{'transition': rule['transition'], 'formula': rule['formula'],
                         'residual': residual} for rule, residual in zip(rules, residuals, strict=True)],
            'scope': 'host executes source snapshots; Gforth is not a sandbox and host enforces component ranges'}
