"""Exact Forth trigonometry across two callers and independent Script replay."""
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
EXAMPLE = ROOT / 'projects/workflow-examples/exact-trig'
CALLERS = {'calc': EXAMPLE / 'calculator.fth', 'independent': EXAMPLE / 'independent.fth'}
GFORTH = os.environ.get('GFORTH', 'gforth')


def tuple_verifier(code, count=5, *, require_value=False):
    """Bind the raw angle claim and compare the computed result in Script.

    The same Script consumes the expected tuple, in reverse order, immediately
    below the claimed and actual two-cell angles. Its prefix checks the claim
    against actual input before evaluating the word. Operation and unit are
    fixed by the compiled Forth entry, and no host arithmetic decides acceptance.
    """
    # Canonical ScriptNum representation for all witness fields, including
    # both the claimed and actual angle. The bare arithmetic word itself is
    # not claimed to enforce this encoding policy.
    guards = b''.join(number(depth) + asm('OP_PICK') + script_num_checks(None) + asm('OP_DROP')
                      for depth in range(count + 4))
    code = (guards + asm('OP_2DUP OP_4 OP_PICK OP_NUMEQUALVERIFY OP_4 OP_PICK '
                'OP_NUMEQUALVERIFY OP_2SWAP OP_2DROP') + code)
    if require_value:
        # Forth true is -1, so generic truthiness would accept error statuses.
        code += asm('OP_DUP OP_1 OP_NUMEQUALVERIFY')
    for i in range(count, 0, -1):
        code += number(2 * i - 1) + asm('OP_ROLL OP_NUMEQUALVERIFY')
    return code + asm('OP_1')


def encoding(result, values, claim=None):
    return list(reversed(result)) + list(values if claim is None else claim) + list(values)


OK_ZERO = (0, 0, 0, 1, 1)
OK_ONE = (1, 0, 0, 1, 1)
UNSUPPORTED = (0, 0, 0, 1, 0)
UNDEFINED = (0, 0, 0, 1, -1)
INVALID = (0, 0, 0, 1, -2)


def rational(numerator, denominator=1):
    return (numerator, 0, 0, denominator, 1)


def radical(sign, radicand, denominator=1):
    return (0, sign, radicand, denominator, 1)


# Independently specified exact values at every supported first and reflected
# quadrant. Angle multiples of 15 degrees requiring two different radicals
# are deliberately not included in the finite one-radical representation.
QUADRANTS = [
    (0, rational(0), rational(1), rational(0)),
    (30, rational(1, 2), radical(1, 3, 2), radical(1, 3, 3)),
    (45, radical(1, 2, 2), radical(1, 2, 2), rational(1)),
    (60, radical(1, 3, 2), rational(1, 2), radical(1, 3)),
    (90, rational(1), rational(0), UNDEFINED),
    (120, radical(1, 3, 2), rational(-1, 2), radical(-1, 3)),
    (135, radical(1, 2, 2), radical(-1, 2, 2), rational(-1)),
    (150, rational(1, 2), radical(-1, 3, 2), radical(-1, 3, 3)),
    (180, rational(0), rational(-1), rational(0)),
    (210, rational(-1, 2), radical(-1, 3, 2), radical(1, 3, 3)),
    (225, radical(-1, 2, 2), radical(-1, 2, 2), rational(1)),
    (240, radical(-1, 3, 2), rational(-1, 2), radical(1, 3)),
    (270, rational(-1), rational(0), UNDEFINED),
    (300, radical(-1, 3, 2), rational(1, 2), radical(-1, 3)),
    (315, radical(-1, 2, 2), radical(1, 2, 2), rational(-1)),
    (330, rational(-1, 2), radical(1, 3, 2), radical(-1, 3, 3)),
    (360, rational(0), rational(1), rational(0)),
]


class ExactTrigForthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sources = {label: SourceCompiler(path.read_text(encoding='utf-8'), source_path=path)
                       for label, path in CALLERS.items()}
        cls.compiled = {}
        for label, source in cls.sources.items():
            for function in ('sin', 'cos', 'tan'):
                for unit in ('deg', 'pi', 'rad'):
                    name = f'{label}-{function}-{unit}'
                    word = source.words[name]
                    artifact = compile_word(word, 'safe')
                    cls.compiled[(label, function, unit)] = (
                        word, artifact.script, tuple_verifier(artifact.script),
                        tuple_verifier(artifact.script, require_value=True))

    def test_two_callers_import_the_same_forth_implementation(self):
        manifest = capabilities()['std/math/exact-trig']
        expected = {f'{function}-{unit}' for function in ('sin', 'cos', 'tan')
                    for unit in ('deg', 'pi', 'rad')}
        self.assertEqual(set(manifest['exports']), expected)
        for name in expected:
            interface = manifest['interfaces'][name]
            self.assertEqual(interface['takes'], ('cell', 'cell'))
            self.assertEqual(interface['gives'], ('cell',) * 5)
            self.assertEqual(interface['failure_mode'], 'status')
        for name, source in self.sources.items():
            rows = [item for item in source.library_imports if item.name == 'std/math/exact-trig']
            self.assertEqual(len(rows), 1, (name, source.library_imports))
        first = [item for item in self.sources['calc'].library_imports if item.name == 'std/math/exact-trig'][0]
        second = [item for item in self.sources['independent'].library_imports if item.name == 'std/math/exact-trig'][0]
        self.assertEqual(first.sha256, second.sha256)
        for function in ('sin', 'cos', 'tan'):
            for unit in ('deg', 'pi', 'rad'):
                self.assertEqual(self.compiled[('calc', function, unit)][1],
                                 self.compiled[('independent', function, unit)][1])

    def test_offline_wheel_installs_and_imports_the_shared_math_word(self):
        # Build from a temporary checkout so setuptools never alters build/ or
        # egg-info in the working tree, and never contact a package index.
        build_python = shutil.which('python3')
        if build_python is None:
            self.skipTest('requires Python with pip, setuptools and wheel')
        probe = subprocess.run([build_python, '-c', 'import pip, setuptools, wheel'],
                               capture_output=True, text=True, timeout=30)
        if probe.returncode:
            self.skipTest('requires Python with pip, setuptools and wheel')
        with TemporaryDirectory(prefix='4thgraph-trig-wheel-') as temp:
            workspace = Path(temp)
            staged, wheels, installed = (workspace / name for name in ('source', 'wheels', 'installed'))
            staged.mkdir()
            wheels.mkdir()
            shutil.copy2(ROOT / 'pyproject.toml', staged / 'pyproject.toml')
            shutil.copy2(ROOT / 'LICENSE', staged / 'LICENSE')
            shutil.copytree(ROOT / 'src', staged / 'src',
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '*.egg-info'))
            environment = os.environ.copy()
            environment.pop('PYTHONPATH', None)
            wheel = subprocess.run([build_python, '-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation',
                                    '--no-index', '--wheel-dir', str(wheels), str(staged)],
                                   cwd=workspace, env=environment, capture_output=True, text=True, timeout=90)
            self.assertEqual(wheel.returncode, 0, wheel.stdout + wheel.stderr)
            wheels_found = list(wheels.glob('*.whl'))
            self.assertEqual(len(wheels_found), 1, wheels_found)
            with ZipFile(wheels_found[0]) as archive:
                self.assertIn('fourthgraph/stdlib/math/exact-trig.fth', archive.namelist())
            installed_result = subprocess.run([build_python, '-m', 'pip', 'install', '--no-index', '--no-deps',
                                               '--target', str(installed), str(wheels_found[0])],
                                              cwd=workspace, env=environment, capture_output=True, text=True, timeout=90)
            self.assertEqual(installed_result.returncode, 0, installed_result.stdout + installed_result.stderr)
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
compiler = SourceCompiler("REQUIRE stdlib/math/exact-trig.fth\\n: caller ( cell cell -- cell cell cell cell cell ) sin-deg ;")
word = compiler.words['caller']
script = compile_word(word, 'safe').script
for numerator, expected in [(30, (1,0,0,2,1)), (210, (-1,0,0,2,1))]:
    assert evaluate(word,numerator,1) == expected
    stack, alt = evaluate_script(script, [encode_num(numerator),encode_num(1)])
    assert tuple(map(decode_num,stack)) == expected and not alt
assert any(item.name == 'std/math/exact-trig' for item in compiler.library_imports)
'''
            result = subprocess.run([build_python, '-I', '-c', isolated, str(installed)], cwd=workspace,
                                    env=environment, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_installed_zipapp_can_require_nested_math_library(self):
        # Exercise the existing zipapp installer with a copied caller, outside
        # the repository, without allowing PYTHONPATH to mask missing files.
        environment = os.environ.copy()
        environment.pop('PYTHONPATH', None)
        with TemporaryDirectory(prefix='4thgraph-trig-zipapp-') as temp:
            workspace = Path(temp)
            prefix = workspace / 'install with spaces'
            installed = subprocess.run([sys.executable, str(ROOT / 'tools/install.py'), '--prefix', str(prefix)],
                                       cwd=workspace, env=environment, capture_output=True, text=True, timeout=60)
            self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
            caller = workspace / 'calculator.fth'
            shutil.copyfile(CALLERS['calc'], caller)
            result = subprocess.run([sys.executable, '-I', str(prefix / 'bin/4thgraph'), str(caller),
                                     '--entry', 'calc-sin-deg', '--optimize', 'safe'], cwd=workspace,
                                    env=environment, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report['entry'], 'calc-sin-deg')
            self.assertTrue(bytes.fromhex(report['script_hex']))
            self.assertIn('std/math/exact-trig', {item['name'] for item in report['libraries']})

    def test_forth_and_script_agree_for_dynamic_angles(self):
        cases = [
            ('sin', 'deg', (30, 1), (1, 0, 0, 2, 1)),
            ('sin', 'deg', (60, 2), (1, 0, 0, 2, 1)),
            ('sin', 'pi', (1, 6), (1, 0, 0, 2, 1)),
            ('sin', 'pi', (2, 12), (1, 0, 0, 2, 1)),
            ('cos', 'deg', (45, 1), (0, 1, 2, 2, 1)),
            ('sin', 'deg', (210, 1), (-1, 0, 0, 2, 1)),
            ('sin', 'pi', (-1, 6), (-1, 0, 0, 2, 1)),
            ('tan', 'deg', (60, 1), (0, 1, 3, 1, 1)),
            ('tan', 'deg', (90, 1), UNDEFINED),
            ('tan', 'pi', (3, 2), UNDEFINED),
            ('sin', 'deg', (17, 1), UNSUPPORTED),
            ('sin', 'pi', (1, 12), UNSUPPORTED),
            ('sin', 'rad', (1, 1), UNSUPPORTED),
            ('sin', 'rad', (0, 1), OK_ZERO),
            ('cos', 'rad', (0, 1), OK_ONE),
            ('sin', 'deg', (360, 1), OK_ZERO),
            ('sin', 'deg', (-360, 1), OK_ZERO),
            ('sin', 'pi', (2, 1), OK_ZERO),
            ('cos', 'pi', (-2, 1), OK_ONE),
        ]
        for label in CALLERS:
            for function, unit, values, expected in cases:
                with self.subTest(caller=label, function=function, unit=unit, values=values):
                    word, code, _, _ = self.compiled[(label, function, unit)]
                    self.assertEqual(evaluate(word, *values), expected)
                    stack, alt = evaluate_script(code, [encode_num(v) for v in values])
                    self.assertEqual(tuple(map(decode_num, stack)), expected)
                    self.assertEqual(alt, [])

    def test_invalid_inputs_are_distinct_from_unsupported_and_undefined(self):
        cases = [(0, 0), (30, -1), (360001, 1), (30, 1001), (390, 1),
                 ((1 << 63) - 1, 1), (-(1 << 63), 1)]
        for label in CALLERS:
            word, code, _, _ = self.compiled[(label, 'sin', 'deg')]
            for values in cases:
                with self.subTest(caller=label, values=values):
                    self.assertEqual(evaluate(word, *values), INVALID)
                    stack, alt = evaluate_script(code, [encode_num(v) for v in values])
                    self.assertEqual(tuple(map(decode_num, stack)), INVALID)
                    self.assertEqual(alt, [])

    def test_profile_boundaries_and_unrepresentable_grid_values(self):
        cases = [
            ('sin', 'deg', (30000, 1000), rational(1, 2)),
            ('sin', 'deg', (360000, 1000), OK_ZERO),
            ('sin', 'pi', (30000, 180000), rational(1, 2)),
            ('sin', 'pi', (360000, 180000), OK_ZERO),
            ('sin', 'pi', (-360000, 180000), OK_ZERO),
            ('sin', 'pi', (1, 180001), INVALID),
            ('sin', 'rad', (0, 180000), OK_ZERO),
            ('sin', 'rad', (0, 180001), INVALID),
        ]
        for label in CALLERS:
            for function, unit, values, expected in cases:
                with self.subTest(caller=label, function=function, unit=unit, values=values):
                    word, code, _, _ = self.compiled[(label, function, unit)]
                    self.assertEqual(evaluate(word, *values), expected)
                    stack, alt = evaluate_script(code, [encode_num(v) for v in values])
                    self.assertEqual(tuple(map(decode_num, stack)), expected)
                    self.assertEqual(alt, [])
            for degrees in (15, 75, 105, 165, 195, 255, 285, 345):
                for function in ('sin', 'cos', 'tan'):
                    word, code, _, _ = self.compiled[(label, function, 'deg')]
                    with self.subTest(caller=label, function=function, degrees=degrees):
                        self.assertEqual(evaluate(word, degrees, 1), UNSUPPORTED)
                        stack, alt = evaluate_script(code, [encode_num(degrees), encode_num(1)])
                        self.assertEqual(tuple(map(decode_num, stack)), UNSUPPORTED)
                        self.assertEqual(alt, [])

    def test_all_profile_quadrants_match_exact_values_in_forth_and_script(self):
        for label in CALLERS:
            for degrees, *expected in QUADRANTS:
                for unit, values in (('deg', (degrees, 1)), ('pi', (degrees, 180))):
                    for function, result in zip(('sin', 'cos', 'tan'), expected, strict=True):
                        with self.subTest(caller=label, unit=unit, degrees=degrees, function=function):
                            word, code, _, _ = self.compiled[(label, function, unit)]
                            self.assertEqual(evaluate(word, *values), result)
                            stack, alt = evaluate_script(code, [encode_num(v) for v in values])
                            self.assertEqual(tuple(map(decode_num, stack)), result)
                            self.assertEqual(alt, [])

    @unittest.skipUnless(shutil.which(GFORTH), 'requires Gforth')
    def test_each_caller_runs_multiple_dynamic_cases_in_real_gforth(self):
        cases = [
            ('sin-deg', (30, 1), (1, 0, 0, 2, 1)),
            ('sin-pi', (1, 6), (1, 0, 0, 2, 1)),
            ('cos-deg', (45, 1), (0, 1, 2, 2, 1)),
            ('sin-deg', (210, 1), (-1, 0, 0, 2, 1)),
            ('tan-deg', (60, 1), (0, 1, 3, 1, 1)),
            ('tan-deg', (90, 1), UNDEFINED),
            ('sin-deg', (17, 1), UNSUPPORTED),
            ('sin-rad', (1, 1), UNSUPPORTED),
            ('sin-deg', (30, 0), INVALID),
        ]
        env = os.environ.copy()
        env['GFORTHPATH'] = os.pathsep.join((str(ROOT / 'src/fourthgraph'), '.', env.get('GFORTHPATH', '')))
        for label, path in CALLERS.items():
            # Keep each caller in a single Gforth process and change only the
            # numeric inputs between invocations. Gforth prints the top first.
            commands = [f'include {path}']
            for function, (numerator, denominator), _ in cases:
                commands.append(f'{numerator} {denominator} {label}-{function} . . . . . cr')
            commands.append('bye')
            result = subprocess.run([GFORTH, '-e', ' '.join(commands)], cwd=ROOT, env=env,
                                    capture_output=True, text=True, timeout=30)
            with self.subTest(caller=label):
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                lines = [tuple(map(int, line.split())) for line in result.stdout.splitlines() if line.strip()]
                self.assertEqual(lines, [tuple(reversed(expected)) for _, _, expected in cases])

    @unittest.skipUnless(has_chain_gang(), 'requires pinned offline chain-gang')
    def test_all_profile_quadrants_on_both_units_in_chain_gang(self):
        for label in CALLERS:
            for degrees, *expected in QUADRANTS:
                for unit, values in (('deg', (degrees, 1)), ('pi', (degrees, 180)),
                                     ('deg', (degrees - 360, 1)), ('pi', (degrees - 360, 180))):
                    for function, result in zip(('sin', 'cos', 'tan'), expected, strict=True):
                        with self.subTest(caller=label, unit=unit, degrees=degrees, function=function):
                            _, _, diagnostic, numeric = self.compiled[(label, function, unit)]
                            self.assertTrue(replay(diagnostic, encoding(result, values)))
                            self.assertEqual(replay(numeric, encoding(result, values)), result[-1] == 1)

    @unittest.skipUnless(has_chain_gang(), 'requires pinned offline chain-gang')
    def test_one_compiled_lock_per_caller_binds_results_to_actual_angle(self):
        cases = [
            ('sin', 'deg', (30, 1), (1, 0, 0, 2, 1)),
            ('sin', 'deg', (210, 1), (-1, 0, 0, 2, 1)),
            ('sin', 'deg', (-360, 1), OK_ZERO),
            ('sin', 'deg', (17, 1), UNSUPPORTED),
            ('sin', 'pi', (1, 6), (1, 0, 0, 2, 1)),
            ('sin', 'pi', (2, 12), (1, 0, 0, 2, 1)),
            ('sin', 'pi', (-1, 6), (-1, 0, 0, 2, 1)),
            ('cos', 'deg', (45, 1), (0, 1, 2, 2, 1)),
            ('tan', 'deg', (60, 1), (0, 1, 3, 1, 1)),
            ('tan', 'deg', (90, 1), UNDEFINED),
            ('sin', 'rad', (1, 1), UNSUPPORTED),
            ('sin', 'rad', (0, 1), OK_ZERO),
            ('sin', 'deg', (30, 0), INVALID),
        ]
        for label in CALLERS:
            for function, unit, values, expected in cases:
                with self.subTest(caller=label, function=function, unit=unit, values=values):
                    _, code, diagnostic_lock, numeric_lock = self.compiled[(label, function, unit)]
                    digest = sha256(code).digest()
                    self.assertTrue(replay(diagnostic_lock, encoding(expected, values)))
                    self.assertEqual(replay(numeric_lock, encoding(expected, values)), expected[-1] == 1)
                    # The caller supplies the result as data, and the same
                    # fixed lock rejects a forged numerator/status/radical.
                    for field in (0, 2, 4):
                        bad = list(expected)
                        bad[field] += 1
                        self.assertFalse(replay(diagnostic_lock, encoding(bad, values)))
                        self.assertFalse(replay(numeric_lock, encoding(bad, values)))
                    self.assertEqual(sha256(code).digest(), digest)

    @unittest.skipUnless(has_chain_gang(), 'requires pinned offline chain-gang')
    def test_equal_results_do_not_authorize_a_different_angle_claim(self):
        # Both angles have the mathematical value 1/2. The claimed raw angle
        # still has to be identical to the actual input at the Script boundary.
        result = (1, 0, 0, 2, 1)
        for label in CALLERS:
            _, _, diagnostic_lock, numeric_lock = self.compiled[(label, 'sin', 'deg')]
            self.assertTrue(replay(numeric_lock, encoding(result, (30, 1))))
            self.assertTrue(replay(numeric_lock, encoding(result, (150, 1))))
            self.assertFalse(replay(numeric_lock, encoding(result, (150, 1), claim=(30, 1))))
            self.assertFalse(replay(diagnostic_lock, encoding(result, (30, 1), claim=(150, 1))))
            self.assertTrue(replay(numeric_lock, encoding(result, (60, 2))))
            self.assertFalse(replay(numeric_lock, encoding(result, (60, 2), claim=(30, 1))))

    @unittest.skipUnless(has_chain_gang(), 'requires pinned offline chain-gang')
    def test_rejects_noncanonical_numeric_angle_witness(self):
        expected = (1, 0, 0, 2, 1)
        for label in CALLERS:
            _, _, _, lock = self.compiled[(label, 'sin', 'deg')]
            raw = b''.join(push(encode_num(v)) for v in reversed(expected))
            raw += push(encode_num(30)) + push(encode_num(1))
            raw += push(b'\x1e\x00') + push(encode_num(1))
            with self.subTest(caller=label):
                self.assertFalse(replay(lock, [], raw_pushes=raw))


if __name__ == '__main__':
    unittest.main()
