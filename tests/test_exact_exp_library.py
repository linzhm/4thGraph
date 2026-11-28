"""The same Forth exp/ln words with runtime inputs across execution paths."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from fourthgraph.bsv.evaluate import evaluate as evaluate_script
from fourthgraph.bsv.script import asm, decode_num, encode_num, number, push
from fourthgraph.compiler.lowering import compile_word
from fourthgraph.compiler.ranges import script_num_checks
from fourthgraph.compiler.source import SourceCompiler, evaluate
from fourthgraph.stdlib import capabilities
from tests.test_cpn_assertion_binding import has_chain_gang, replay

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'projects/workflow-examples/exact-exp'
CALLERS = {'calc': EXAMPLE / 'calculator.fth',
           'independent': EXAMPLE / 'independent.fth'}
GFORTH = os.environ.get('GFORTH', 'gforth')


def tuple_verifier(code, input_count, *, require_value=False, out_count=4):
    """Test-only lock binds the raw claim and all result fields to the input.

    Each source word alone is arithmetic, not an authorization or transaction
    assertion. Canonical ScriptNum encoding is enforced by this wrapper.
    """
    guards = b''.join(number(depth) + asm('OP_PICK') + script_num_checks(None) + asm('OP_DROP')
                      for depth in range(out_count + 2 * input_count))
    binding = b''
    for i in range(input_count):
        binding += (number(input_count - 1 - i) + asm('OP_PICK')
                    + number(2 * input_count - i) + asm('OP_PICK OP_NUMEQUALVERIFY'))
    for i in range(input_count):
        binding += number(2 * input_count - 1 - i) + asm('OP_ROLL OP_DROP')
    script = guards + binding + code
    if require_value:
        script += asm('OP_DUP OP_1 OP_NUMEQUALVERIFY')
    for i in range(out_count, 0, -1):
        script += number(2 * i - 1) + asm('OP_ROLL OP_NUMEQUALVERIFY')
    return script + asm('OP_1')


def witness(result, values, claim=None):
    return list(reversed(result)) + list(values if claim is None else claim) + list(values)


UNSUPPORTED = (0, 0, 1, 0)
UNDEFINED = (0, 0, 1, -1)
INVALID = (0, 0, 1, -2)

# Exact expected structures independently stated, no numeric approximation to e.
EXP_CASES = [
    ((0, 1), (0, 1, 1, 1)),
    ((1, 1), (1, 1, 1, 1)),
    ((1, 2), (1, 1, 2, 1)),
    ((-3, 7), (1, -3, 7, 1)),
    ((2, 4), (1, 2, 4, 1)),
    ((360000, 180000), (1, 360000, 180000, 1)),
    ((-360000, 180000), (1, -360000, 180000, 1)),
    ((0, 0), INVALID), ((1, -1), INVALID),
    ((360001, 1), INVALID), ((-360001, 1), INVALID),
    ((1, 180001), INVALID),
]
LN_CASES = [
    ((0, 1, 1), (0, 0, 1, 1)),
    ((0, 2, 2), (0, 0, 1, 1)),
    ((1, 1, 1), (0, 1, 1, 1)),
    ((1, 0, 7), (0, 0, 7, 1)),
    ((1, 1, 2), (0, 1, 2, 1)),
    ((1, -3, 7), (0, -3, 7, 1)),
    ((1, 2, 4), (0, 2, 4, 1)),
    ((0, 0, 1), UNDEFINED), ((0, -1, 1), UNDEFINED),
    ((0, 2, 1), UNSUPPORTED), ((0, 1, 2), UNSUPPORTED),
    ((2, 1, 1), INVALID), ((-1, 1, 1), INVALID),
    ((1, 1, 0), INVALID), ((0, 1, -1), INVALID),
    ((1, 360001, 1), INVALID), ((1, -360001, 1), INVALID),
    ((1, 1, 180001), INVALID),
]
COMPOSE_CASES = [
    ((0, 1), (0, 0, 1, 1)),
    ((0, 7), (0, 0, 1, 1)),
    ((1, 1), (0, 1, 1, 1)),
    ((1, 2), (0, 1, 2, 1)),
    ((-3, 7), (0, -3, 7, 1)),
    ((2, 4), (0, 2, 4, 1)),
    ((-360000, 180000), (0, -360000, 180000, 1)),
    ((1, 0), INVALID), ((1, -1), INVALID),
    ((360001, 1), INVALID), ((1, 180001), INVALID),
]


class ExactExpForthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources = {label: SourceCompiler(path.read_text(encoding='utf-8'), source_path=path)
                       for label, path in CALLERS.items()}
        cls.words = {}
        for label, source in cls.sources.items():
            for suffix, arity in (('exp', 2), ('ln', 3), ('ln-exp', 2)):
                word = source.words[f'{label}-{suffix}']
                script = compile_word(word, 'safe').script
                cls.words[label, suffix] = (word, script, tuple_verifier(script, arity),
                                             tuple_verifier(script, arity, require_value=True))

    def test_shared_source_and_identical_caller_artifacts(self):
        for source in self.sources.values():
            self.assertEqual(len([x for x in source.library_imports if x.name == 'std/math/exact-exp']), 1)
        self.assertEqual(self.sources['calc'].library_imports[0].sha256,
                         self.sources['independent'].library_imports[0].sha256)
        for suffix in ('exp', 'ln', 'ln-exp'):
            self.assertEqual(self.words['calc', suffix][1], self.words['independent', suffix][1])
        manifest = capabilities()['std/math/exact-exp']
        self.assertTrue({'exact-e', 'exact-exp', 'exact-ln'} <= set(manifest['exports']))

    def test_source_and_script_evaluators_agree(self):
        for label in CALLERS:
            for suffix, cases in (('exp', EXP_CASES), ('ln', LN_CASES), ('ln-exp', COMPOSE_CASES)):
                word, code, _, _ = self.words[label, suffix]
                for values, expected in cases:
                    with self.subTest(caller=label, word=suffix, values=values):
                        self.assertEqual(evaluate(word, *values), expected)
                        stack, alt = evaluate_script(code, [encode_num(v) for v in values])
                        self.assertEqual(tuple(map(decode_num, stack)), expected)
                        self.assertEqual(alt, [])
            e = self.sources[label].words[f'{label}-e']
            self.assertEqual(evaluate(e), (1, 1, 1))
            stack, alt = evaluate_script(compile_word(e, 'safe').script, [])
            self.assertEqual(tuple(map(decode_num, stack)), (1, 1, 1))
            self.assertEqual(alt, [])

    def test_offline_wheel_includes_and_loads_exact_exp(self):
        build_python = shutil.which('python3')
        if build_python is None:
            self.skipTest('requires Python with pip, setuptools and wheel')
        probe = subprocess.run([build_python, '-c', 'import pip, setuptools, wheel'],
                               capture_output=True, text=True, timeout=30)
        if probe.returncode:
            self.skipTest('requires Python with pip, setuptools and wheel')
        with TemporaryDirectory(prefix='4thgraph-exp-wheel-') as temp:
            workspace = Path(temp)
            staged, wheels, installed = (workspace / x for x in ('source', 'wheels', 'installed'))
            staged.mkdir()
            wheels.mkdir()
            shutil.copy2(ROOT / 'pyproject.toml', staged / 'pyproject.toml')
            shutil.copy2(ROOT / 'LICENSE', staged / 'LICENSE')
            shutil.copytree(ROOT / 'src', staged / 'src',
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '*.egg-info'))
            env = os.environ.copy()
            env.pop('PYTHONPATH', None)
            build = subprocess.run([build_python, '-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation',
                                    '--no-index', '--wheel-dir', str(wheels), str(staged)],
                                   cwd=workspace, env=env, capture_output=True, text=True, timeout=90)
            self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
            artifacts = list(wheels.glob('*.whl'))
            self.assertEqual(len(artifacts), 1, artifacts)
            with ZipFile(artifacts[0]) as archive:
                self.assertIn('fourthgraph/stdlib/math/exact-exp.fth', archive.namelist())
            result = subprocess.run([build_python, '-m', 'pip', 'install', '--no-index', '--no-deps',
                                     '--target', str(installed), str(artifacts[0])], cwd=workspace, env=env,
                                    capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            isolated = '''\
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import fourthgraph
from fourthgraph.compiler.source import SourceCompiler, evaluate
from fourthgraph.compiler.lowering import compile_word
from fourthgraph.bsv.evaluate import evaluate as evaluate_script
from fourthgraph.bsv.script import encode_num, decode_num
assert Path(fourthgraph.__file__).resolve().is_relative_to(Path(sys.argv[1]).resolve())
compiler = SourceCompiler("REQUIRE stdlib/math/exact-exp.fth\\n: caller ( cell cell -- cell cell cell cell ) exact-exp ;")
word = compiler.words['caller']
script = compile_word(word, 'safe').script
for inputs, expected in [((0, 1), (0, 1, 1, 1)), ((-3, 7), (1, -3, 7, 1))]:
    assert evaluate(word, *inputs) == expected
    stack, alt = evaluate_script(script, list(map(encode_num, inputs)))
    assert tuple(map(decode_num, stack)) == expected and not alt
assert any(x.name == 'std/math/exact-exp' for x in compiler.library_imports)
'''
            result = subprocess.run([build_python, '-I', '-c', isolated, str(installed)], cwd=workspace,
                                    env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_installed_zipapp_can_compile_caller_outside_checkout(self):
        env = os.environ.copy()
        env.pop('PYTHONPATH', None)
        with TemporaryDirectory(prefix='4thgraph-exp-zipapp-') as temp:
            workspace = Path(temp)
            prefix = workspace / 'install with spaces'
            installed = subprocess.run([sys.executable, str(ROOT / 'tools/install.py'), '--prefix', str(prefix)],
                                       cwd=workspace, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
            caller = workspace / 'calculator.fth'
            shutil.copyfile(CALLERS['calc'], caller)
            result = subprocess.run([sys.executable, '-I', str(prefix / 'bin/4thgraph'), str(caller),
                                     '--entry', 'calc-ln-exp', '--optimize', 'safe'], cwd=workspace,
                                    env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report['entry'], 'calc-ln-exp')
            self.assertTrue(bytes.fromhex(report['script_hex']))
            self.assertIn('std/math/exact-exp', {x['name'] for x in report['libraries']})

    @unittest.skipUnless(shutil.which(GFORTH), 'requires Gforth')
    def test_both_callers_execute_dynamic_inputs_in_real_gforth(self):
        cases = [('exp', (0, 1), (0, 1, 1, 1)),
                 ('exp', (1, 1), (1, 1, 1, 1)),
                 ('ln', (0, 1, 1), (0, 0, 1, 1)),
                 ('ln', (1, 1, 1), (0, 1, 1, 1)),
                 ('ln-exp', (1, 2), (0, 1, 2, 1)),
                 ('ln-exp', (0, 7), (0, 0, 1, 1)),
                 ('ln-exp', (-3, 7), (0, -3, 7, 1)),
                 ('ln-exp', (2, 4), (0, 2, 4, 1)),
                 ('ln', (0, 0, 1), UNDEFINED), ('ln', (0, -1, 1), UNDEFINED),
                 ('ln', (0, 2, 1), UNSUPPORTED), ('ln-exp', (1, 0), INVALID)]
        env = os.environ.copy()
        env['GFORTHPATH'] = os.pathsep.join((str(ROOT / 'src/fourthgraph'), '.', env.get('GFORTHPATH', '')))
        for label, path in CALLERS.items():
            commands = [f'include {path}', f'{label}-e . . . cr']
            for suffix, values, _ in cases:
                commands.append(' '.join(map(str, values)) + f' {label}-{suffix} . . . . cr')
            commands.append('bye')
            result = subprocess.run([GFORTH, '-e', ' '.join(commands)], cwd=ROOT, env=env,
                                    capture_output=True, text=True, timeout=30)
            with self.subTest(caller=label):
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                lines = [tuple(map(int, line.split())) for line in result.stdout.splitlines() if line.strip()]
                self.assertEqual(lines, [(1, 1, 1)] + [tuple(reversed(row[2])) for row in cases])

    @unittest.skipUnless(has_chain_gang(), 'requires pinned offline chain-gang')
    def test_symbolic_e_in_chain_gang(self):
        for label in CALLERS:
            e = self.sources[label].words[f'{label}-e']
            script = compile_word(e, 'safe').script
            lock = tuple_verifier(script, 0, out_count=3)
            self.assertTrue(replay(lock, witness((1, 1, 1), ())))
            self.assertFalse(replay(lock, witness((0, 1, 1), ())))
            self.assertFalse(replay(lock, witness((1, 2, 1), ())))

    @unittest.skipUnless(has_chain_gang(), 'requires pinned offline chain-gang')
    def test_reusable_locks_accept_and_reject_runtime_inputs(self):
        for label in CALLERS:
            for suffix, cases in (('exp', EXP_CASES), ('ln', LN_CASES), ('ln-exp', COMPOSE_CASES)):
                _, code, diagnostic, success = self.words[label, suffix]
                digest = sha256(code).digest()
                for values, expected in cases:
                    with self.subTest(caller=label, word=suffix, values=values):
                        self.assertTrue(replay(diagnostic, witness(expected, values)))
                        self.assertEqual(replay(success, witness(expected, values)), expected[-1] == 1)
                        for field in range(4):
                            forged = list(expected)
                            forged[field] += 1
                            self.assertFalse(replay(diagnostic, witness(forged, values)))
                        self.assertEqual(sha256(code).digest(), digest)

    @unittest.skipUnless(has_chain_gang(), 'requires pinned offline chain-gang')
    def test_equivalent_values_still_bind_raw_inputs(self):
        # These symbolic values are mathematically equal; raw claims cannot
        # be switched because the wrapper binds each cell of the input.
        for label in CALLERS:
            _, _, diagnostic, _ = self.words[label, 'exp']
            self.assertTrue(replay(diagnostic, witness((1, 2, 4, 1), (2, 4))))
            self.assertFalse(replay(diagnostic, witness((1, 2, 4, 1), (2, 4), claim=(1, 2))))
            _, _, diagnostic, _ = self.words[label, 'ln']
            self.assertTrue(replay(diagnostic, witness((0, 0, 1, 1), (0, 2, 2))))
            self.assertFalse(replay(diagnostic, witness((0, 0, 1, 1), (0, 2, 2), claim=(0, 1, 1))))

    @unittest.skipUnless(has_chain_gang(), 'requires pinned offline chain-gang')
    def test_noncanonical_scriptnum_is_rejected_by_wrapper(self):
        for label in CALLERS:
            _, _, _, lock = self.words[label, 'exp']
            expected = (1, 1, 1, 1)
            raw = b''.join(push(encode_num(v)) for v in reversed(expected))
            raw += push(encode_num(1)) + push(encode_num(1))
            raw += push(b'\x01\x00') + push(encode_num(1))
            self.assertFalse(replay(lock, [], raw_pushes=raw))


if __name__ == '__main__':
    unittest.main()
