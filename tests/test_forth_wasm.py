"""Exercise the native Forth WASM build and the published ABI."""

from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.cli import main
from fourthgraph.compiler.api import BUILD_SCHEMA

try:
    import wasmtime
except ImportError:
    wasmtime = None


def invoke(arguments):
    output = StringIO()
    with redirect_stdout(output):
        status = main(arguments)
    return status, json.loads(output.getvalue())


@unittest.skipIf(wasmtime is None, "install tools/requirements-linear-wasm.txt")
class ForthWasmTests(unittest.TestCase):
    def test_build_exports_and_packages_a_self_contained_module(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "sum.fth").write_text("""
                create table 3 , 5 ,
                : sum-bytes ( address length -- sum ) { address length -- }
                    0 length 0 ?do address i + c@ + loop ;
            """, encoding="utf-8")
            entry = root / "main.fth"
            entry.write_text("""
                REQUIRE sum.fth
                : pair ( value -- first second ) dup 1+ ;
                : verify ( address length -- sum offset )
                    dup 0= if 2drop 0 input-base exit then
                    sum-bytes table @ + pair drop input-base ;
                export verify
            """, encoding="utf-8")
            destination = root / "build"
            status, receipt = invoke(["build", str(entry), "--kind", "wasm", "--output", str(destination)])
            self.assertEqual((status, receipt["schema"]), (0, BUILD_SCHEMA))
            manifest = json.loads((destination / "manifest.json").read_bytes())
            abi = json.loads((destination / "abi.json").read_bytes())
            self.assertEqual(set(manifest["sources"]), {"main.fth", "sum.fth"})
            self.assertEqual([entry["name"] for entry in abi["exports"]], ["verify"])
            self.assertEqual(abi["exports"][0]["inputs"], ["address", "length"])
            for filename, item in manifest["artifacts"].items():
                raw = (destination / filename).read_bytes()
                self.assertEqual((item["bytes"], item["sha256"]), (len(raw), sha256(raw).hexdigest()))
            engine = wasmtime.Engine()
            module = wasmtime.Module.from_file(engine, str(destination / "contract.wasm"))
            self.assertFalse(module.imports)
            store = wasmtime.Store(engine)
            exports = wasmtime.Instance(store, module, []).exports(store)
            base = abi["memory"]["input_base"]
            exports["memory"].write(store, b"\x02\x05\x09", base)
            self.assertEqual(exports["verify"](store, base, 3), [19, base])
            self.assertEqual(exports["verify"](store, base, 0), [0, base])
            self.assertEqual(invoke(["build", str(entry), "--kind", "wasm", "--output", str(destination)])[0], 2)

    def test_invalid_control_flow_fails_without_publishing_output(self):
        cases = (
            (": f ( condition -- ) if 1 then ;", "IF branches"),
            (": f ( -- ) begin exit until ;", "unreachable Forth condition"),
            (": f ( -- ) 2 0 do 1 loop ;", "loop body must preserve"),
            (": f ( -- ) drop ;", "stack underflow"),
        )
        for body, diagnostic in cases:
            with self.subTest(body=body), TemporaryDirectory() as directory:
                source = Path(directory, "bad.fth")
                source.write_text(body + "\nexport f\n", encoding="utf-8")
                destination = Path(directory, "build")
                status, receipt = invoke(["build", str(source), "--kind", "wasm", "--output", str(destination)])
                self.assertEqual(status, 2)
                self.assertIn(diagnostic, receipt["diagnostic"]["message"])
                self.assertFalse(destination.exists())
