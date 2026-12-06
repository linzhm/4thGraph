"""Build and exercise the source-only Forth ML-DSA verifier."""

from hashlib import sha256
from importlib.util import find_spec
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "projects" / "ml-dsa"
SOURCE = PROJECT / "forth" / "wasm" / "verify.fth"
ENTRY = "ml-dsa-verify"


@unittest.skipUnless(find_spec("wasmtime"), "requires Python wasmtime")
class MlDsaWasmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import wasmtime

        openssl = shutil.which(os.environ.get("ML_DSA_OPENSSL", "openssl"))
        if openssl is None:
            raise unittest.SkipTest("requires OpenSSL with ML-DSA support")
        algorithms = subprocess.run([openssl, "list", "-signature-algorithms"], check=True, text=True,
                                    capture_output=True, timeout=30).stdout
        if any(f"ML-DSA-{profile}" not in algorithms for profile in (44, 65, 87)):
            raise unittest.SkipTest("requires OpenSSL with all three ML-DSA algorithms")

        directory = TemporaryDirectory(prefix="ml-dsa-wasm-test-")
        cls.addClassCleanup(directory.cleanup)
        cls.package = Path(directory.name) / "compiled"
        command = [sys.executable, "-m", "fourthgraph.cli", "build", str(SOURCE),
                   "--kind", "wasm", "--output", str(cls.package)]
        result = subprocess.run(command, cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
                                text=True, capture_output=True, timeout=30)
        if result.returncode:
            raise AssertionError(f"Forth CLI failed: {result.stdout}{result.stderr}")
        cls.report = json.loads(result.stdout)
        cls.abi = json.loads((cls.package / "abi.json").read_text(encoding="utf-8"))
        cls.manifest = json.loads((cls.package / "manifest.json").read_text(encoding="utf-8"))
        cls.engine = wasmtime.Engine()
        cls.module = wasmtime.Module(cls.engine, (cls.package / "contract.wasm").read_bytes())
        cls.store_type, cls.instance_type = wasmtime.Store, wasmtime.Instance

        with patch.object(sys, "path", [str(PROJECT / "reference"), *sys.path]):
            from fourthgraph.wallet.ml_dsa.fips204 import PARAMETER_SETS
            from mldsa import test_only_vector

        messages = ((b"", b""), (bytes(range(137)), b"payment context"), (b"m", bytes(range(255))))
        cls.vectors = []
        for profile in PARAMETER_SETS:
            for index, (message, context) in enumerate(messages):
                key, signature = test_only_vector(bytes([index + 1]) * 32, message,
                                                  context=context, openssl=openssl, parameters=profile)
                cls.vectors.append((profile.name, (key, message, signature, context)))

    def instance(self):
        store = self.store_type(self.engine)
        exports = self.instance_type(store, self.module, []).exports(store)
        return store, exports

    def arguments(self, store, exports, buffers):
        offset = self.abi["memory"]["input_base"]
        arguments = []
        memory = exports["memory"]
        for value in buffers:
            memory.write(store, value, offset)
            arguments.extend((offset, len(value)))
            offset += len(value)
        return arguments

    def verify(self, store, exports, buffers):
        return exports[ENTRY](store, *self.arguments(store, exports, buffers))

    def test_cli_builds_standalone_wasm_and_source_abi(self):
        self.assertEqual(self.report["status"], "passed")
        self.assertEqual(sorted(path.name for path in self.package.iterdir()),
                         ["abi.json", "contract.wasm", "manifest.json"])
        self.assertEqual(list(self.module.imports), [])
        self.assertEqual({export.name for export in self.module.exports}, {"memory", ENTRY})
        self.assertEqual(self.abi["schema"], "4thgraph.forth-wasm-abi/1")
        self.assertEqual(self.abi["cell"], {
            "type": "i64", "bytes": 8, "byte_order": "little", "true": -1, "false": 0,
        })
        self.assertEqual(self.abi["exports"], [{
            "name": ENTRY,
            "inputs": [
                "public-key", "public-key-bytes", "message", "message-bytes",
                "signature", "signature-bytes", "context", "context-bytes",
            ],
            "outputs": ["valid"],
        }])
        self.assertEqual(self.abi["memory"]["export"], "memory")
        self.assertLess(self.abi["memory"]["input_base"], self.abi["memory"]["initial_bytes"])
        for name in ("shake.fth", "polynomial.fth", "verify.fth"):
            self.assertEqual(self.manifest["sources"][name], sha256(SOURCE.with_name(name).read_bytes()).hexdigest())

    def test_openssl_vectors_and_changed_buffers(self):
        store, exports = self.instance()
        for profile, buffers in self.vectors:
            with self.subTest(profile=profile, context_bytes=len(buffers[3])):
                self.assertEqual(self.verify(store, exports, buffers), -1)
                for field, raw in enumerate(buffers):
                    changed = bytes((raw[0] ^ 1,)) + raw[1:] if raw else b"\x01"
                    mutated = buffers[:field] + (changed,) + buffers[field + 1:]
                    with self.subTest(changed_field=field):
                        self.assertEqual(self.verify(store, exports, mutated), 0)
                self.assertEqual(self.verify(store, exports, buffers), -1)

        fresh_store, fresh_exports = self.instance()
        self.assertEqual(self.verify(fresh_store, fresh_exports, self.vectors[-1][1]), -1)
        self.assertEqual(self.verify(store, exports, self.vectors[0][1]), -1)

    def test_memory_spans_and_input_lengths(self):
        store, exports = self.instance()
        buffers = self.vectors[0][1]
        arguments = self.arguments(store, exports, buffers)
        base = self.abi["memory"]["input_base"]
        end = exports["memory"].data_len(store)
        self.assertEqual(exports[ENTRY](store, *arguments), -1)
        for index, value in (
            (0, -1), (0, base - 1), (0, end), (0, (1 << 32) + base),
            (1, arguments[1] - 1), (2, end + 1), (3, -1), (3, end),
            (4, end - 1), (5, arguments[5] + 1), (6, base - 1), (7, 256),
        ):
            with self.subTest(argument=index, value=value):
                changed = arguments.copy()
                changed[index] = value
                self.assertEqual(exports[ENTRY](store, *changed), 0)
        arguments[2] = arguments[6] = end
        self.assertEqual(exports[ENTRY](store, *arguments), -1)
