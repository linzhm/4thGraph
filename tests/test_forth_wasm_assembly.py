"""Exercise locking and unlocking scripts exported by compiler-generated WASM."""
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from fourthgraph.bsv.script import asm, number
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.workflow.forth_cpn_compile import compile_forth_cpn
from tests.test_cpn_assertion_binding import has_chain_gang, replay

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'projects/workflow-examples/joint-equations/bivariate-quadratic.fth'
QUADRATIC = ROOT / 'projects/workflow-examples/joint-complex-quadratic/quadratic-calculator.fth'
NODE = shutil.which('node')

@unittest.skipUnless(importlib.util.find_spec('wasmtime'), 'requires Python wasmtime')
class ForthWasmAssemblyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import wasmtime
        from fourthgraph.workflow.forth_wasm import build_forth_wasm
        cls.tmp = TemporaryDirectory(prefix='4thgraph-wasm-assembly-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.folder = Path(cls.tmp.name)
        cls.package = cls.folder / 'bivariate'
        cls.report = build_forth_wasm(SOURCE, cls.package)
        cls.wasm = (cls.package / 'contract.wasm').read_bytes()
        cls.manifest = json.loads((cls.package / 'manifest.json').read_text())
        cls.engine = wasmtime.Engine()
        cls.module = wasmtime.Module(cls.engine, cls.wasm)
        if cls.module.imports:
            raise AssertionError('generated WASM must not import host callbacks')
        cls.store = wasmtime.Store(cls.engine)
        cls.instance = wasmtime.Instance(cls.store, cls.module, [])
        cls.exports = cls.instance.exports(cls.store)
        _, mapping = compile_forth_cpn(SOURCE, target='script', allow_input_subsets=True)
        cls.expected_lock = bytes.fromhex(mapping['artifact']['script_hex'])

    def read(self, offset, length):
        return bytes(self.exports['memory'].read(self.store, offset, offset + length))

    def assemble(self, values):
        self.assertEqual(len(values), self.exports['input_count'](self.store))
        self.exports['memory'].write(self.store, struct.pack('<' + 'q' * len(values), *values),
                                     self.exports['input_ptr'](self.store))
        status = self.exports['build_unlock'](self.store)
        ptr, size = self.exports['unlock_ptr'](self.store), self.exports['unlock_len'](self.store)
        return status, self.read(ptr, size)

    def lock(self):
        return self.read(self.exports['lock_ptr'](self.store), self.exports['lock_len'](self.store))

    def test_cli_produces_the_same_three_artifacts(self):
        output = self.folder / 'cli'
        cmd = [sys.executable, '-m', 'fourthgraph.cli', 'cpn', 'build-forth-wasm',
               str(SOURCE), '--output', str(output)]
        result = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['status'], 'built')
        self.assertEqual(sorted(p.name for p in output.iterdir()),
                         ['contract.wasm', 'manifest.json', 'template.script'])
        for p in output.iterdir():
            self.assertEqual(p.read_bytes(), (self.package / p.name).read_bytes())

    def test_compiled_lock_and_profile_match_the_typed_graph(self):
        self.assertEqual(self.exports['input_count'](self.store), 10)
        self.assertEqual(self.lock(), self.expected_lock)
        self.assertEqual(len(self.expected_lock), 300)
        # The Script is a first-class project artifact, not only a byte range
        # embedded inside the auxiliary WASM module. All three sources must
        # refer to exactly the same compiled program.
        template = (self.package / 'template.script').read_bytes()
        self.assertEqual(template, self.expected_lock)
        self.assertEqual(template, self.lock())
        for record in (self.manifest['script'], self.report['script']):
            self.assertEqual(record, {'file': 'template.script', 'bytes': len(template),
                                      'sha256': sha256(template).hexdigest()})
        for record in (self.manifest['module'], self.report['module'], self.manifest['artifact']):
            self.assertEqual(record, {'file': 'contract.wasm', 'bytes': len(self.wasm),
                                      'sha256': sha256(self.wasm).hexdigest()})
        profile = json.loads(self.read(self.exports['profile_ptr'](self.store),
                                       self.exports['profile_len'](self.store)))
        self.assertEqual(profile, self.manifest['profile'])
        self.assertEqual(profile['input_place_order'],
                         ['x', 'y', 'p1', 'q1', 'r1', 'c1', 'p2', 'q2', 'r2', 'c2'])
        self.assertEqual(profile['locking_script_sha256'], sha256(self.expected_lock).hexdigest())
        self.assertEqual(sha256(self.wasm).hexdigest(), self.manifest['artifact']['sha256'])

    def test_shortest_push_bytes_with_one_dynamic_module(self):
        rows = [[0, -1, 1, 16, 17, -2, 127, 128, -127, -128],
                [3, 4, 255, -255, 256, -256, 1000, -1000, 0, -1],
                [10, -10, 0, -1, 1, 2, 15, 16, 17, 128]]
        rows.extend([[0, 0, *([v] * 8)] for v in range(1, 17)])
        for row in rows:
            with self.subTest(values=row):
                status, script_sig = self.assemble(row)
                self.assertEqual(status, 0)
                self.assertEqual(script_sig, b''.join(map(number, row)))
                self.assertEqual(self.lock(), self.expected_lock)

    def test_overflow_and_bad_values_do_not_reuse_old_output(self):
        self.assertTrue(self.assemble([3, 4, 1, 0, 1, -25, 0, 1, 0, -12])[1])
        for index, value in ((0, -11), (0, 11), (1, -11), (1, 11),
                             (2, -1001), (2, 1001), (9, -1001), (9, 1001),
                             (2, -(1 << 63)), (2, (1 << 63) - 1),
                             (0, -(1 << 31)), (0, (1 << 31) - 1)):
            row = [0] * 10
            row[index] = value
            with self.subTest(index=index, value=value):
                status, script_sig = self.assemble(row)
                self.assertEqual(status, -1)
                self.assertEqual(script_sig, b'')
                self.assertEqual(self.read(self.exports['unlock_ptr'](self.store), 50), bytes(50))
                self.assertEqual(self.lock(), self.expected_lock)
        self.assertTrue(self.assemble([3, 4, 1, 0, 1, -25, 0, 1, 0, -12])[1])

    @unittest.skipUnless(has_chain_gang(), 'requires pinned offline chain-gang')
    def test_raw_wasm_generated_scriptsig_is_replayed(self):
        rows = [([3, 4, 1, 0, 1, -25, 0, 1, 0, -12], True),
                ([4, 3, 1, 0, 1, -25, 0, 1, 0, -12], True),
                ([3, -4, 1, 0, 1, -25, 0, 1, 0, -12], False),
                ([1, 2, 1, 0, 0, -1, 0, 0, 1, -4], True),
                ([1, -2, 1, 0, 0, -1, 0, 0, 1, -4], True),
                ([1, 3, 1, 0, 0, -1, 0, 0, 1, -4], False),
                # The witness supplies coefficients; zero equations accept.
                # This is not a lock binding a specific claimed equation.
                ([0] * 10, True), ([3, -4] + [0] * 8, True)]
        for row, expected in rows:
            with self.subTest(values=row):
                status, raw_script_sig = self.assemble(row)
                self.assertEqual(status, 0)
                self.assertEqual(replay(self.lock(), [], raw_pushes=raw_script_sig), expected)
        _, raw_script_sig = self.assemble([0] * 10)
        self.assertTrue(raw_script_sig.startswith(b'\x00'))
        self.assertFalse(replay(self.lock(), [], raw_pushes=b'\x01\x80' + raw_script_sig[1:]))

    @unittest.skipUnless(has_chain_gang(), 'requires pinned offline chain-gang')
    def test_packaged_template_and_wasm_witness_spend_same_actual_prevout(self):
        """Use exactly the packaged lock and WASM-produced unlocking bytes.

        These are unfunded synthetic wire transactions: Script execution and
        outpoint lookup are checked locally, with no network inclusion claim.
        """
        from fourthgraph.bsv.chain_gang import validate_at_heights

        lock = (self.package / 'template.script').read_bytes()
        status, unlocking = self.assemble([3, 4, 1, 0, 1, -25, 0, 1, 0, -12])
        self.assertEqual(status, 0)
        parent = Transaction((Input(b'\x78' * 32, 0),), (Output(10000, lock),))
        spend = Transaction((Input(parent.txid_wire(), 0, unlocking),),
                            (Output(9000, asm('OP_1')),))
        actual_parent = Transaction.parse(parent.serialize())
        actual_spend = Transaction.parse(spend.serialize())
        self.assertEqual(actual_parent.outputs[0].script, lock)
        self.assertEqual(actual_spend.inputs[0].script, unlocking)
        self.assertEqual(actual_spend.inputs[0].txid, actual_parent.txid_wire())
        validate_at_heights(actual_spend, (actual_parent,), spend_height=4,
                            activation_height=2, utxo_heights=(3,))

        other_parent = Transaction((Input(b'\x79' * 32, 0),), (Output(10000, lock),))
        with self.assertRaises(ValueError):
            validate_at_heights(actual_spend, (other_parent,), spend_height=4,
                                activation_height=2, utxo_heights=(3,))
        status, wrong_unlocking = self.assemble([3, -4, 1, 0, 1, -25, 0, 1, 0, -12])
        self.assertEqual(status, 0)
        wrong_spend = actual_spend.with_script(0, wrong_unlocking)
        with self.assertRaises(ValueError):
            validate_at_heights(wrong_spend, (actual_parent,), spend_height=4,
                                activation_height=2, utxo_heights=(3,))

    @unittest.skipUnless(NODE, 'requires Node WebAssembly runtime')
    def test_node_executes_the_same_module_without_python_or_host_imports(self):
        javascript = r'''
const fs = require('fs');
(async () => {
  const bytes = fs.readFileSync(process.argv[1]);
  const mod = await WebAssembly.compile(bytes);
  const imports = WebAssembly.Module.imports(mod);
  const e = (await WebAssembly.instantiate(mod, {})).exports;
  const lock = Buffer.from(e.memory.buffer, e.lock_ptr(), e.lock_len()).toString('hex');
  const rows = [[3,4,1,0,1,-25,0,1,0,-12],[3,-4,1,0,1,-25,0,1,0,-12],
                [1,2,1,0,0,-1,0,0,1,-4]];
  const out = rows.map(row => {
    const view = new DataView(e.memory.buffer);
    row.forEach((v,i) => view.setBigInt64(e.input_ptr()+i*8, BigInt(v), true));
    const status = e.build_unlock();
    return {status, script: Buffer.from(e.memory.buffer,e.unlock_ptr(),e.unlock_len()).toString('hex')};
  });
  console.log(JSON.stringify({imports, lock, count: e.input_count(), out}));
})().catch(e => { console.error(e); process.exitCode = 1; });
'''
        result = subprocess.run([NODE, '-e', javascript, str(self.package / 'contract.wasm')],
                                cwd=self.folder, env={}, text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data['imports'], [])
        self.assertEqual(data['count'], 10)
        self.assertEqual(bytes.fromhex(data['lock']), self.expected_lock)
        rows = [[3,4,1,0,1,-25,0,1,0,-12],[3,-4,1,0,1,-25,0,1,0,-12],
                [1,2,1,0,0,-1,0,0,1,-4]]
        for out, row in zip(data['out'], rows, strict=True):
            self.assertEqual(out['status'], 0)
            self.assertEqual(bytes.fromhex(out['script']), b''.join(map(number, row)))
            if has_chain_gang():
                self.assertEqual(replay(self.expected_lock, [], raw_pushes=bytes.fromhex(out['script'])), row != rows[1])

    def test_other_forth_cpn_builds_its_own_module_and_lock(self):
        import wasmtime
        from fourthgraph.workflow.forth_wasm import build_forth_wasm
        package = self.folder / 'quadratic'
        report = build_forth_wasm(QUADRATIC, package)
        _, mapping = compile_forth_cpn(QUADRATIC, target='script', allow_input_subsets=True)
        expected = bytes.fromhex(mapping['artifact']['script_hex'])
        wasm = (package / 'contract.wasm').read_bytes()
        self.assertEqual((package / 'template.script').read_bytes(), expected)
        self.assertEqual(report['script'], {'file': 'template.script', 'bytes': len(expected),
                                            'sha256': sha256(expected).hexdigest()})
        self.assertNotEqual(sha256(wasm).hexdigest(), sha256(self.wasm).hexdigest())
        self.assertNotEqual(report['profile']['source_model_sha256'], self.report['profile']['source_model_sha256'])
        module = wasmtime.Module(self.engine, wasm)
        self.assertEqual(module.imports, [])
        store = wasmtime.Store(self.engine)
        e = wasmtime.Instance(store, module, []).exports(store)
        self.assertEqual(e['input_count'](store), 5)
        lock = bytes(e['memory'].read(store, e['lock_ptr'](store), e['lock_ptr'](store) + e['lock_len'](store)))
        self.assertEqual(lock, expected)
        self.assertNotEqual(lock, self.expected_lock)
        row = [1, 0, 1, 0, -1]
        e['memory'].write(store, struct.pack('<5q', *row), e['input_ptr'](store))
        self.assertEqual(e['build_unlock'](store), 0)
        ptr, size = e['unlock_ptr'](store), e['unlock_len'](store)
        raw = bytes(e['memory'].read(store, ptr, ptr + size))
        self.assertEqual(raw, b''.join(map(number, row)))
        if has_chain_gang():
            self.assertTrue(replay(lock, [], raw_pushes=raw))

    def test_modified_formula_produces_distinct_source_bound_module(self):
        import wasmtime
        from fourthgraph.workflow.forth_wasm import build_forth_wasm
        stage = self.folder / 'changed'
        stage.mkdir()
        graph = stage / SOURCE.name
        shutil.copyfile(SOURCE, graph)
        formula = stage / 'bivariate-quadratic-formulas.fth'
        shutil.copyfile(SOURCE.parent / formula.name, formula)
        source = formula.read_text()
        token = 'y y int* r int* int+ c int+ ;'
        self.assertIn(token, source)
        formula.write_text(source.replace(token, 'y y int* r int* int+ c int- ;', 1))
        package = stage / 'package'
        report = build_forth_wasm(graph, package)
        _, mapping = compile_forth_cpn(graph, target='script', allow_input_subsets=True)
        expected = bytes.fromhex(mapping['artifact']['script_hex'])
        self.assertNotEqual(report['profile']['source_model_sha256'], self.report['profile']['source_model_sha256'])
        self.assertNotEqual(expected, self.expected_lock)
        self.assertNotEqual(sha256((package / 'contract.wasm').read_bytes()).hexdigest(), sha256(self.wasm).hexdigest())
        module = wasmtime.Module(self.engine, (package / 'contract.wasm').read_bytes())
        store = wasmtime.Store(self.engine)
        e = wasmtime.Instance(store, module, []).exports(store)
        lock = bytes(e['memory'].read(store, e['lock_ptr'](store), e['lock_ptr'](store)+e['lock_len'](store)))
        self.assertEqual(lock, expected)
        row = [3, 4, 1, 0, 1, 25, 0, 1, 0, -12]
        e['memory'].write(store, struct.pack('<10q', *row), e['input_ptr'](store))
        self.assertEqual(e['build_unlock'](store), 0)
        ptr, size = e['unlock_ptr'](store), e['unlock_len'](store)
        raw = bytes(e['memory'].read(store, ptr, ptr+size))
        self.assertEqual(raw, b''.join(map(number, row)))
        if has_chain_gang():
            self.assertTrue(replay(lock, [], raw_pushes=raw))
            self.assertFalse(replay(self.expected_lock, [], raw_pushes=raw))

    def test_kernel_portable_scriptnum_boundary(self):
        import wasmtime
        from fourthgraph.workflow.forth_wasm_kernel import kernel_wat
        wat = kernel_wat(b'{}', b'\x51', [(-2147483647, 2147483646)])
        module = wasmtime.Module(self.engine, wasmtime.wat2wasm(wat))
        self.assertEqual(module.imports, [])
        store = wasmtime.Store(self.engine)
        e = wasmtime.Instance(store, module, []).exports(store)
        def run(value):
            e['memory'].write(store, struct.pack('<q', value), e['input_ptr'](store))
            status = e['build_unlock'](store)
            ptr, size = e['unlock_ptr'](store), e['unlock_len'](store)
            return status, bytes(e['memory'].read(store, ptr, ptr+size))
        for value in (-2147483647, -65536, -32768, -256, -255, -128, -127,
                      -17, -16, -2, -1, 0, 1, 16, 17, 127, 128, 255, 256,
                      32767, 32768, 65535, 65536, 2147483646):
            with self.subTest(value=value):
                self.assertEqual(run(value), (0, number(value)))
        for value in (-(1 << 63), -(1 << 31), 2147483647, 1 << 31, (1 << 63)-1):
            with self.subTest(value=value):
                self.assertEqual(run(value), (-1, b''))
                self.assertEqual(e['unlock_len'](store), 0)

    def test_output_directory_not_overwritten_and_bad_source_rejected(self):
        from fourthgraph.workflow.forth_wasm import build_forth_wasm
        from fourthgraph.workflow.path_verify import PathError
        before = (self.package / 'contract.wasm').read_bytes()
        before_template = (self.package / 'template.script').read_bytes()
        before_manifest = (self.package / 'manifest.json').read_bytes()
        with self.assertRaises(PathError):
            build_forth_wasm(SOURCE, self.package)
        self.assertEqual((self.package / 'contract.wasm').read_bytes(), before)
        self.assertEqual((self.package / 'template.script').read_bytes(), before_template)
        self.assertEqual((self.package / 'manifest.json').read_bytes(), before_manifest)
        stage = self.folder / 'bad-source'
        stage.mkdir()
        graph = stage / SOURCE.name
        shutil.copyfile(SOURCE, graph)
        formula = stage / 'bivariate-quadratic-formulas.fth'
        shutil.copyfile(SOURCE.parent / formula.name, formula)
        formula.write_text(formula.read_text().replace('y y int* r int* int+ c int+ ;', 'bogus-op ;', 1))
        with self.assertRaises((PathError, ValueError, RuntimeError)):
            build_forth_wasm(graph, stage / 'out')
        self.assertFalse((stage / 'out' / 'contract.wasm').exists())
        self.assertFalse((stage / 'out' / 'template.script').exists())
        self.assertFalse((stage / 'out' / 'manifest.json').exists())

    def test_failed_publication_preserves_existing_empty_directory(self):
        from fourthgraph.workflow.forth_wasm import build_forth_wasm

        output = self.folder / 'empty-output'
        output.mkdir()
        with patch.object(Path, 'rename', side_effect=OSError('publish failed')):
            with self.assertRaisesRegex(OSError, 'publish failed'):
                build_forth_wasm(SOURCE, output)
        self.assertTrue(output.is_dir())
        self.assertEqual(list(output.iterdir()), [])
        build_forth_wasm(SOURCE, output)
        self.assertEqual((output / 'template.script').read_bytes(), self.expected_lock)


if __name__ == '__main__':
    unittest.main()
