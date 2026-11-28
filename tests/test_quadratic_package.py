"""Exercise one built Forth quadratic package without its source or compiler.

The Script engine uses synthetic unfunded transactions; this is not a chain
or consensus-inclusion test.  Runtime still requires Python, 4thGraph and
Wasmtime as reported by the package.
"""
import importlib.util
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fourthgraph.workflow.formula_constraints import compile_assertion_mapping
from fourthgraph.workflow.forth_cpn_compile import compile_forth_cpn
from fourthgraph.workflow.forth_quadratic import solve_forth_quadratic
from tests.test_cpn_assertion_binding import has_chain_gang, replay

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'projects/workflow-examples/joint-complex-quadratic'
SOURCE = EXAMPLE / 'quadratic-calculator.fth'
FORMULA = EXAMPLE / 'quadratic-calculator-formulas.fth'


@unittest.skipUnless(importlib.util.find_spec('wasmtime'), 'requires Python wasmtime')
class QuadraticPackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.temporary = TemporaryDirectory(prefix='4thgraph-compiled-package-test-')
        cls.home = Path(cls.temporary.name)
        cls.source_dir = cls.home / 'source'
        cls.source_dir.mkdir()
        cls.source = cls.source_dir / SOURCE.name
        shutil.copyfile(SOURCE, cls.source)
        shutil.copyfile(FORMULA, cls.source_dir / FORMULA.name)
        cls.package = cls.home / 'package'
        cls.package.mkdir()
        # Existing direct compiler is the independent byte-for-byte baseline.
        compiled, _ = compile_forth_cpn(cls.source, target='local')
        model, _, variables, params, _, graph, _ = compiled
        expected = compile_assertion_mapping(model, variables, params, target='script',
                                              typed_graph=graph, allow_input_subsets=True)
        if expected['status'] != 'compiled':
            raise AssertionError(expected)
        cls.expected_script = bytes.fromhex(expected['artifact']['script_hex'])
        legacy, code = solve_forth_quadratic(cls.source, [1, 0, -2], domain='real')
        if code:
            raise AssertionError(legacy)
        cls.expected_model_sha256 = legacy['model_sha256']
        env = os.environ.copy()
        env['PYTHONPATH'] = os.pathsep.join((str(ROOT / 'src'), env.get('PYTHONPATH', '')))
        cls.base_env = env
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn',
                   'build-forth-quadratic', str(cls.source), '--output', str(cls.package)]
        built = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
        if built.returncode:
            raise AssertionError((built.stdout, built.stderr))
        cls.package_sha256 = json.loads(built.stdout)['manifest_sha256']
        # Only the build gets source files. The isolated runtime cannot read
        # *any* .fth file, including the original fixture still in the repo.
        shutil.rmtree(cls.source_dir)
        guard_dir = cls.home / 'guard'
        guard_dir.mkdir()
        marker = cls.home / 'guard-loaded'
        (guard_dir / 'sitecustomize.py').write_text('''\
import os, sys
def audit(event, args):
    if event == 'open' and args and isinstance(args[0], (str, bytes, os.PathLike)):
        p = os.fsdecode(args[0])
        if p.lower().endswith('.fth'):
            raise AssertionError('runtime attempted to open Forth source')
sys.addaudithook(audit)
def blocked(*args, **kwargs):
    raise AssertionError('runtime attempted to compile or interpret source')
from fourthgraph.compiler import source, script_builder
from fourthgraph.workflow import forth_cpn, forth_quadratic, formula_constraints, complex_quadratic
source.SourceCompiler.__init__ = blocked
script_builder.ScriptBuilder.__init__ = blocked
forth_cpn.load_forth_graph = blocked
forth_quadratic.load_forth_graph = blocked
forth_quadratic.compile_typed_model = blocked
forth_quadratic._source_model = blocked
forth_quadratic._polynomial = blocked
formula_constraints.compile_typed_model = blocked
complex_quadratic._polynomial = blocked
import wasmtime
wasmtime.wat2wasm = blocked
wasmtime.Module.__init__ = blocked
wasmtime.Module.from_file = blocked
if os.environ.get('QUADRATIC_FORBID_DESERIALIZE') == '1':
    wasmtime.Module.deserialize = blocked
if os.environ.get('QUADRATIC_INCOMPATIBLE_MACHINE') == '1':
    import platform
    platform.machine = lambda: 'not-the-build-machine'
with open(os.environ['QUADRATIC_GUARD_MARKER'], 'w') as f:
    f.write('active')
''', encoding='utf-8')
        cls.runtime_env = env.copy()
        cls.runtime_env['QUADRATIC_GUARD_MARKER'] = str(marker)
        cls.runtime_env['PYTHONPATH'] = os.pathsep.join((str(guard_dir), env['PYTHONPATH']))
        cls.marker = marker

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()
        super().tearDownClass()

    def run_package(self, coefficients, domain='real', *extra, expected_sha=None, include_expected=True,
                    forbid_deserialize=False, incompatible_machine=False):
        command = [sys.executable, str(self.package / 'run.py'), *map(str, coefficients),
                   '--domain', domain, *map(str, extra)]
        if include_expected:
            command.extend(('--expected-package-sha256',
                            self.package_sha256 if expected_sha is None else expected_sha))
        env = self.runtime_env.copy()
        if forbid_deserialize:
            env['QUADRATIC_FORBID_DESERIALIZE'] = '1'
        if incompatible_machine:
            env['QUADRATIC_INCOMPATIBLE_MACHINE'] = '1'
        self.marker.unlink(missing_ok=True)
        result = subprocess.run(command, cwd=self.home, env=env,
                                capture_output=True, text=True, timeout=30)
        self.assertTrue(self.marker.exists(), f'sitecustomize guard did not load: {result.stderr}')
        self.assertNotIn('Error in sitecustomize', result.stderr)
        try:
            report = json.loads(result.stdout)
        except ValueError:
            self.fail(f'package did not emit JSON: {result.stdout!r}; stderr={result.stderr!r}')
        return result, report

    def test_same_package_solves_multiple_problems_and_rejects_foreign_certificate(self):
        certificate = self.home / 'sqrt2-certificate.json'
        manifest = json.loads((self.package / 'manifest.json').read_text(encoding='utf-8'))
        candidate_sha256 = sha256(self.expected_script).hexdigest()
        self.assertEqual(manifest['artifacts']['candidate.script']['sha256'], candidate_sha256)
        cases = [
            ((1, 0, -2), 'real', 8, ['(0 - sqrt(8))/2', '(0 + sqrt(8))/2']),
            ((1, -2, 1), 'real', 0, ['1']),
            ((1, 0, 1), 'real', -4, []),
            ((1, 0, 1), 'complex', -4, None),
        ]
        for coefficients, domain, delta, expected in cases:
            extra = ('--write-certificate', certificate) if coefficients == (1, 0, -2) else ()
            with self.subTest(coefficients=coefficients, domain=domain):
                process, report = self.run_package(coefficients, domain, *extra)
                self.assertEqual(process.returncode, 0, (report, process.stderr))
                self.assertEqual(report['status'], 'verified', report)
                self.assertEqual(report['package']['manifest_sha256'], self.package_sha256)
                # The solver does not execute this candidate Script. The
                # package carries and checks the same compiled bytes for
                # every set of parameters.
                self.assertEqual(sha256((self.package / 'candidate.script').read_bytes()).hexdigest(),
                                 candidate_sha256)
                if coefficients == (1, 0, -2):
                    self.assertEqual(report['model_sha256'], self.expected_model_sha256)
                self.assertEqual(report['discriminant'], delta)
                self.assertTrue(report['verification']['wasm_executed'])
                self.assertEqual(report['verification']['checker']['host_imports'], 0)
                self.assertEqual(report['verification']['checker']['binary_origin'], 'serialized_native')
                self.assertFalse(report['package']['source_read_at_runtime'])
                self.assertFalse(report['package']['source_compilation_at_runtime'])
                self.assertEqual(report['package']['solver'], 'existing 4thGraph Python host solver')
                if expected is not None:
                    self.assertEqual([root['value'] for root in report['roots']], expected)
                else:
                    self.assertEqual([root['imaginary'] for root in report['roots']], ['-1', '1'])
                if coefficients == (1, -2, 1):
                    self.assertEqual(report['roots'][0]['multiplicity'], 2)
        self.assertTrue(certificate.exists())
        same, report = self.run_package((1, 0, -2), 'real', '--certificate', certificate)
        self.assertEqual(same.returncode, 0, (report, same.stderr))
        # Same mathematical roots still represent a different statement.
        wrong, report = self.run_package((2, 0, -4), 'real', '--certificate', certificate)
        self.assertNotEqual(wrong.returncode, 0, (report, wrong.stderr))
        self.assertEqual(report['status'], 'rejected')

    def test_new_ranges(self):
        original = sha256((self.package / 'manifest.json').read_bytes()).hexdigest()
        cases = [(1, 0, -2), (1_000_000, 0, 1_000_000), (-1_000_000, 0, -1_000_000)]
        cases += [(a, b, c) for a in (-1_000_000, 1_000_000)
                  for b in (-1_000_000, 1_000_000) for c in (-1_000_000, 1_000_000)]
        for a, b, c in cases:
            for domain in ('real', 'complex'):
                with self.subTest(a=a, b=b, c=c, domain=domain):
                    process, report = self.run_package((a, b, c), domain)
                    self.assertEqual(process.returncode, 0, (report, process.stderr))
                    self.assertEqual(report['status'], 'verified')
                    self.assertTrue(report['verification']['wasm_executed'])
                    self.assertEqual(report['discriminant'], b * b - 4 * a * c)
                    self.assertEqual(report['model']['coefficients'], [a, b, c])
                    self.assertEqual(report['package']['manifest_sha256'], original)
                    self.assertFalse(report['package']['source_compilation_at_runtime'])
        for position in range(3):
            for value in (-1_000_001, 1_000_001):
                coeffs = [1, 0, 0]
                coeffs[position] = value
                with self.subTest(coefficients=coeffs):
                    process, report = self.run_package(coeffs)
                    self.assertNotEqual(process.returncode, 0, report)
                    self.assertEqual(report['status'], 'unsupported')
        process, report = self.run_package((0, 1, 1))
        self.assertNotEqual(process.returncode, 0, report)
        self.assertEqual(report['status'], 'unsupported')

    def test_packaged_wasm_rejects_malicious_raw_wire(self):
        # Exercise packaged WASM without Python parsing or its floor witness.
        import wasmtime
        config = wasmtime.Config()
        config.consume_fuel = True
        engine = wasmtime.Engine(config)
        module = wasmtime.Module(engine, (self.package / 'checker.wasm').read_bytes())
        self.assertEqual(module.imports, [])
        store = wasmtime.Store(engine)
        store.set_fuel(1_000_000)
        exports = wasmtime.Instance(store, module, []).exports(store)
        # D = 5 * 10^12, the largest positive discriminant in the profile.
        wire = [1, 1, 2, 1_000_000, 1_000_000, -1_000_000,
                -1_000_000, -1, 5_000_000_000_000, 2_000_000, 0, 1,
                -1_000_000, 1, 5_000_000_000_000, 2_000_000, 0, 1,
                11, -12, 13, 14, 11, -12, 13, 14, 2_236_067]
        def verify(values):
            exports['memory'].write(store, struct.pack('<27q', *values), 0)
            return exports['verify'](store)
        self.assertEqual(verify(wire), 1)
        for slot in (3, 4, 5):
            for value in (1_000_001, -1_000_001, -(1 << 63), (1 << 63) - 1):
                forged = wire.copy(); forged[slot] = value
                with self.subTest(slot=slot, value=value):
                    self.assertEqual(verify(forged), -5)
        for value in (-1, 2_236_066, 2_236_068, -(1 << 63), (1 << 63) - 1):
            forged = wire.copy(); forged[26] = value
            with self.subTest(floor=value):
                self.assertEqual(verify(forged), -8)
        for slot in range(6, 18):
            for value in (-(1 << 63), (1 << 63) - 1):
                forged = wire.copy(); forged[slot] = value
                with self.subTest(root_field=slot, value=value):
                    self.assertNotEqual(verify(forged), 1)

    def test_large_user_certificate_tampering_rejected_by_wasm(self):
        coeffs = (1_000_000, 1_000_000, -1_000_000)
        process, valid = self.run_package(coeffs)
        self.assertEqual(process.returncode, 0, valid)
        self.assertEqual(valid['discriminant'], 5_000_000_000_000)
        path = self.home / 'untrusted-large-certificate.json'
        cert = valid['certificate']
        path.write_text(json.dumps(cert), encoding='utf-8')
        process, report = self.run_package(coeffs, 'real', '--certificate', path)
        self.assertEqual(process.returncode, 0, report)
        self.assertTrue(report['verification']['wasm_executed'])
        self.assertEqual(report['certificate_origin'], 'caller-supplied')
        for field, value in (('p', -(1 << 63)), ('radicand', (1 << 63) - 1),
                             ('denominator', -(1 << 63)), ('sign', (1 << 63) - 1),
                             ('imaginary', 1), ('multiplicity', 2)):
            with self.subTest(field=field, value=value):
                forged = json.loads(json.dumps(cert))
                forged['roots'][0][field] = value
                path.write_text(json.dumps(forged), encoding='utf-8')
                process, report = self.run_package(coeffs, 'real', '--certificate', path)
                self.assertNotEqual(process.returncode, 0, report)
                self.assertEqual(report['status'], 'rejected')
                self.assertTrue(report['verification']['wasm_executed'])
        for value in (1 << 63, -(1 << 63) - 1):
            with self.subTest(outside_wire=value):
                forged = json.loads(json.dumps(cert))
                forged['roots'][0]['radicand'] = value
                path.write_text(json.dumps(forged), encoding='utf-8')
                process, report = self.run_package(coeffs, 'real', '--certificate', path)
                self.assertNotEqual(process.returncode, 0, report)
                self.assertEqual(report['status'], 'rejected')
                self.assertEqual(report['verification']['reason'], 'invalid_root_encoding')
                self.assertFalse(report['verification']['wasm_executed'])
        forged = json.loads(json.dumps(cert))
        forged['roots'][1] = forged['roots'][0].copy()
        path.write_text(json.dumps(forged), encoding='utf-8')
        process, report = self.run_package(coeffs, 'real', '--certificate', path)
        self.assertNotEqual(process.returncode, 0, report)
        self.assertEqual(report['verification']['reason'], 'duplicate_root')
        self.assertTrue(report['verification']['wasm_executed'])

    @unittest.skipUnless(has_chain_gang(), 'requires pinned offline chain-gang')
    def test_candidate_script_is_existing_compiler_output_and_runs_independently(self):
        actual = (self.package / 'candidate.script').read_bytes()
        self.assertEqual(actual, self.expected_script)
        self.assertEqual(len(actual), 185)
        for values, expected in (([1, 0, 1, 0, -1], True),
                                 # Same Script and same z=1, different c:
                                 # x²−1 accepts while x²−2 rejects.
                                 ([1, 0, 1, 0, -2], False),
                                 ([0, 0, 1, 0, -1], False),
                                 ([0, 1, 1, 0, 1], True),
                                 ([0, -1, 1, 0, 1], True),
                                 ([1, 0, 1_000_000, 0, -1_000_000], True),
                                 ([-1, 0, -1_000_000, 0, 1_000_000], True),
                                 ([0, 0, 1, 1_000_000, 0], True),
                                 ([0, 0, 1, -1_000_000, 0], True),
                                 ([10, 0, 10_000, 0, -1_000_000], True),
                                 ([-10, 0, -10_000, 0, 1_000_000], True),
                                 # Each out-of-range case has zero residual;
                                 # failure therefore exercises the input guard.
                                 ([1, 0, 1_000_001, -1_000_000, -1], False),
                                 ([1, 0, -1_000_001, 1_000_000, 1], False),
                                 ([1, 0, -1_000_000, 1_000_001, -1], False),
                                 ([1, 0, 1_000_000, -1_000_001, 1], False),
                                 ([1, 0, -1_000_000, -1, 1_000_001], False),
                                 ([1, 0, 1_000_000, 1, -1_000_001], False),
                                 ([11, 0, 1, -11, 0], False),
                                 ([0, 11, 1, 0, 121], False)):
            with self.subTest(values=values):
                self.assertEqual(replay(actual, values), expected)

    def test_manifest_reports_real_cpn_bindings_without_invented_join(self):
        manifest = json.loads((self.package / 'manifest.json').read_text(encoding='utf-8'))
        graph = manifest['cpn_report']
        self.assertEqual(graph['places'], ['z_re', 'z_im', 'a', 'b', 'c'])
        self.assertEqual(graph['transitions'], ['real', 'imag'])
        self.assertEqual(graph['join_nodes'], [])
        self.assertEqual(manifest['parameters']['task_parameters'], ['a', 'b', 'c', 'domain'])
        self.assertEqual(manifest['parameters']['candidate_witness'], ['z_re', 'z_im'])
        self.assertEqual({(edge['source_place'], edge['consumer_transition']) for edge in graph['bindings']},
                         {(place, transition) for place in graph['places'] for transition in graph['transitions']})
        self.assertEqual(len(graph['bindings']), 10)
        for edge in graph['bindings']:
            references = edge['artifact_references']
            for kind in ('input_guard', 'shared_input_copy', 'predicate'):
                span = references[kind]
                self.assertLessEqual(0, span['start'])
                self.assertLess(span['start'], span['end_exclusive'])
                self.assertLessEqual(span['end_exclusive'], len(self.expected_script))
        self.assertIn('not available', graph['alternatives'])

    def test_one_build_compiles_the_existing_sources_only_once(self):
        from fourthgraph.workflow import forth_cpn, formula_constraints, quadratic_package
        import wasmtime
        with TemporaryDirectory(prefix='4thgraph-build-count-') as temp:
            target = Path(temp) / 'out'
            target.mkdir()
            with patch.object(forth_cpn, 'load_forth_graph', wraps=forth_cpn.load_forth_graph) as graph_load, \
                 patch.object(formula_constraints, 'compile_typed_model',
                              wraps=formula_constraints.compile_typed_model) as typed_compile, \
                 patch.object(wasmtime, 'wat2wasm', wraps=wasmtime.wat2wasm) as wat_compile, \
                 patch.object(formula_constraints, 'parse_net', side_effect=AssertionError('JSON graph parser')), \
                 patch.object(json, 'load', side_effect=AssertionError('JSON load')), \
                 patch.object(json, 'loads', side_effect=AssertionError('JSON loads')):
                report = quadratic_package.build_forth_quadratic(SOURCE, target)
            self.assertEqual(report['status'], 'built')
            self.assertEqual(graph_load.call_count, 1)
            self.assertEqual(typed_compile.call_count, 1)
            self.assertEqual(wat_compile.call_count, 1)

    def test_build_rejects_unapproved_verifier_bytes_before_native_compilation(self):
        from fourthgraph.workflow import quadratic_package
        import wasmtime
        with TemporaryDirectory(prefix='4thgraph-unapproved-checker-') as temp:
            target = Path(temp) / 'out'
            target.mkdir()
            # This is a valid empty WASM module, but not the approved checker.
            with patch.object(wasmtime, 'wat2wasm', return_value=b'\x00asm\x01\x00\x00\x00'), \
                 patch.object(wasmtime.Module, '__init__', side_effect=AssertionError('native compile called')):
                with self.assertRaisesRegex(quadratic_package.UnsupportedPackage, 'approved quadratic verifier'):
                    quadratic_package.build_forth_quadratic(SOURCE, target)
            self.assertEqual(list(target.iterdir()), [])

    def test_artifact_tampering_is_rejected(self):
        for name in ('candidate.script', 'checker.wasm', 'checker.cwasm'):
            path = self.package / name
            original = path.read_bytes()
            modified = bytearray(original)
            modified[-1] ^= 1
            try:
                path.write_bytes(modified)
                with self.subTest(artifact=name):
                    process, report = self.run_package((1, 0, -2), forbid_deserialize=True)
                    self.assertNotEqual(process.returncode, 0, (report, process.stderr))
                    self.assertNotEqual(report['status'], 'verified')
                    self.assertNotIn('runtime attempted to compile or interpret source', process.stderr)
            finally:
                path.write_bytes(original)

    def test_missing_or_wrong_external_approval_never_deserializes(self):
        env = self.runtime_env.copy()
        env['QUADRATIC_FORBID_DESERIALIZE'] = '1'
        command = [sys.executable, str(self.package / 'run.py'), '1', '0', '-2', '--domain', 'real']
        for extra in ([], ['--expected-package-sha256', '00' * 32]):
            with self.subTest(extra=extra):
                self.marker.unlink(missing_ok=True)
                result = subprocess.run(command + extra, cwd=self.home, env=env,
                                        capture_output=True, text=True, timeout=30)
                self.assertTrue(self.marker.exists(), f'sitecustomize guard did not load: {result.stderr}')
                self.assertNotIn('Error in sitecustomize', result.stderr)
                self.assertNotEqual(result.returncode, 0, (result.stdout, result.stderr))
                self.assertNotIn('runtime attempted to compile or interpret source', result.stdout + result.stderr)

    def test_existing_cli_runs_the_same_source_free_package(self):
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn', 'solve-forth-quadratic',
                   '--package', str(self.package), '1', '0', '-2', '--domain', 'real',
                   '--expected-package-sha256', self.package_sha256]
        self.marker.unlink(missing_ok=True)
        result = subprocess.run(command, cwd=self.home, env=self.runtime_env,
                                capture_output=True, text=True, timeout=30)
        self.assertTrue(self.marker.exists(), f'sitecustomize guard did not load: {result.stderr}')
        self.assertNotIn('Error in sitecustomize', result.stderr)
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        report = json.loads(result.stdout)
        self.assertEqual(report['status'], 'verified')
        self.assertEqual(report['model_sha256'], self.expected_model_sha256)

    def test_existing_cli_rejects_tampered_launcher_before_deserialize(self):
        # A launcher cannot be trusted to validate itself: use the separately
        # trusted installed CLI to inspect an altered run.py instead.
        path = self.package / 'run.py'
        original = path.read_bytes()
        try:
            path.write_bytes(original + b'\n# changed launcher\n')
            command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn', 'solve-forth-quadratic',
                       '--package', str(self.package), '1', '0', '-2', '--domain', 'real',
                       '--expected-package-sha256', self.package_sha256]
            env = self.runtime_env.copy()
            env['QUADRATIC_FORBID_DESERIALIZE'] = '1'
            self.marker.unlink(missing_ok=True)
            result = subprocess.run(command, cwd=self.home, env=env,
                                    capture_output=True, text=True, timeout=30)
            self.assertTrue(self.marker.exists(), f'sitecustomize guard did not load: {result.stderr}')
            self.assertNotIn('Error in sitecustomize', result.stderr)
            self.assertNotEqual(result.returncode, 0, (result.stdout, result.stderr))
            self.assertNotIn('runtime attempted to compile or interpret source', result.stderr)
            self.assertNotEqual(json.loads(result.stdout)['status'], 'verified')
        finally:
            path.write_bytes(original)

    def test_manifest_rewrite_cannot_reuse_old_approval(self):
        path = self.package / 'manifest.json'
        original = path.read_bytes()
        try:
            manifest = json.loads(original)
            manifest['source']['formula_sha256'] = '00' * 32
            path.write_text(json.dumps(manifest), encoding='utf-8')
            process, report = self.run_package((1, 0, -2), forbid_deserialize=True)
            self.assertNotEqual(process.returncode, 0, (report, process.stderr))
            self.assertNotEqual(report['status'], 'verified')
            self.assertNotIn('runtime attempted to compile or interpret source', process.stderr)
        finally:
            path.write_bytes(original)

    def test_reapproved_manifest_cannot_replace_the_pinned_portable_checker(self):
        wasm_path = self.package / 'checker.wasm'
        manifest_path = self.package / 'manifest.json'
        original_wasm, original_manifest = wasm_path.read_bytes(), manifest_path.read_bytes()
        try:
            other = b'\x00asm\x01\x00\x00\x00'
            wasm_path.write_bytes(other)
            manifest = json.loads(original_manifest)
            manifest['artifacts']['checker.wasm']['bytes'] = len(other)
            manifest['artifacts']['checker.wasm']['sha256'] = sha256(other).hexdigest()
            manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
            reapproved = sha256(manifest_path.read_bytes()).hexdigest()
            process, report = self.run_package((1, 0, -2), expected_sha=reapproved,
                                               forbid_deserialize=True)
            self.assertNotEqual(process.returncode, 0, (report, process.stderr))
            self.assertEqual(report['status'], 'rejected')
            self.assertIn('approved quadratic verifier profile', report['reason'])
            self.assertNotIn('runtime attempted to compile or interpret source', process.stderr)
        finally:
            wasm_path.write_bytes(original_wasm)
            manifest_path.write_bytes(original_manifest)

    def test_incompatible_machine_is_unsupported_without_recompilation(self):
        process, report = self.run_package((1, 0, -2), forbid_deserialize=True, incompatible_machine=True)
        self.assertNotEqual(process.returncode, 0, (report, process.stderr))
        self.assertEqual(report['status'], 'unsupported')
        self.assertNotIn('runtime attempted to compile or interpret source', process.stderr)

    def test_nonempty_directory_and_changed_source_are_rejected(self):
        directory = self.home / 'cannot-overwrite'
        directory.mkdir()
        marker = directory / 'keep'
        marker.write_text('untouched', encoding='utf-8')
        command = [sys.executable, '-m', 'fourthgraph.workflow.protocol', 'cpn', 'build-forth-quadratic']
        result = subprocess.run(command + [str(SOURCE), '--output', str(directory)], cwd=ROOT,
                                env=self.base_env, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(result.returncode, 0, (result.stdout, result.stderr))
        self.assertEqual(marker.read_text(), 'untouched')
        self.assertEqual({p.name for p in directory.iterdir()}, {'keep'})
        changed = self.home / 'changed-source'
        changed.mkdir()
        (changed / SOURCE.name).write_bytes(SOURCE.read_bytes() + b'\n\\ identity changed\n')
        shutil.copyfile(FORMULA, changed / FORMULA.name)
        output = self.home / 'changed-output'
        output.mkdir()
        result = subprocess.run(command + [str(changed / SOURCE.name), '--output', str(output)], cwd=ROOT,
                                env=self.base_env, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(result.returncode, 0, (result.stdout, result.stderr))
        self.assertEqual(list(output.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
