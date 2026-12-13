"""Exercise the native Forth WASM build and the published ABI."""

from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
import zlib

from fourthgraph.cli import main
from fourthgraph.compiler.api import BUILD_SCHEMA
from fourthgraph.compiler.wasm import build_package
from fourthgraph.compiler.wasm_binary import strip_name_section

try:
    import wasmtime
except ImportError:
    wasmtime = None


def invoke(arguments):
    output = StringIO()
    with redirect_stdout(output):
        status = main(arguments)
    return status, json.loads(output.getvalue())


class WasmNameSectionTests(unittest.TestCase):
    def test_strips_only_the_name_custom_section(self):
        header = b"\x00asm\x01\x00\x00\x00"
        names = b"\x00\x05\x04name"
        metadata = b"\x00\x0a\x05names\x00\x01\x02\x03"
        type_section = b"\x01\x01\x00"
        wasm = header + names + type_section + metadata + names
        self.assertEqual(strip_name_section(wasm), header + type_section + metadata)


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

    def test_stack_shuffles_copy_original_values_before_overwriting(self):
        cases = (
            ("dup", 1, [11, 11]),
            ("swap", 2, [22, 11]),
            ("nip", 2, [22]),
            ("tuck", 2, [22, 11, 22]),
            ("rot", 3, [22, 33, 11]),
            ("-rot", 3, [33, 11, 22]),
            ("2swap", 4, [33, 44, 11, 22]),
            ("2over", 4, [11, 22, 33, 44, 11, 22]),
        )
        definitions = [": quotient ( divisor dividend -- value ) swap / ;\nexport quotient\n"]
        for operation, count, expected in cases:
            name = f"shuffle-{operation}"
            inputs = " ".join(f"v{i}" for i in range(count))
            outputs = " ".join(f"r{i}" for i in range(len(expected)))
            definitions.append(f": {name} ( prefix {inputs} -- prefix {outputs} ) {operation} ;\nexport {name}\n")
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "shuffle.fth"
            source.write_text("".join(definitions), encoding="utf-8")
            destination = root / "build"
            build_package(source, None, destination)
            engine = wasmtime.Engine()
            module = wasmtime.Module.from_file(engine, str(destination / "contract.wasm"))
            store = wasmtime.Store(engine)
            exports = wasmtime.Instance(store, module, []).exports(store)
            for operation, count, expected in cases:
                with self.subTest(operation=operation):
                    values = (11, 22, 33, 44)[:count]
                    self.assertEqual(exports[f"shuffle-{operation}"](store, -99, *values), [-99, *expected])
            self.assertEqual(exports["quotient"](store, 6, 30), 5)
            with self.assertRaises(wasmtime.Trap):
                exports["quotient"](store, 0, 30)

    def test_invalid_control_flow_fails_without_publishing_output(self):
        cases = (
            (": f ( condition -- ) if 1 then ;", "IF branches"),
            (": f ( -- ) begin exit until ;", "unreachable Forth condition"),
            (": f ( -- ) 2 0 do 1 loop ;", "loop body must preserve"),
            (": f ( -- ) drop ;", "stack underflow"),
            (": f ( a b c -- ) 2over ;", "stack underflow"),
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

    def test_direct_package_build_validates_template_outputs(self):
        invalid = (({"name": "bad name"}, "script template name"),
                   ({"storage_tag": "short"}, "storage_tag"))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "main.fth"
            source.write_text(": verify ( -- flag ) true ;\nexport verify\n")
            destination = root / "build"
            specification = {"source": "main.fth", "entry": "lock", "name": "fixture"}
            for update, diagnostic in invalid:
                with self.subTest(update=update), self.assertRaisesRegex(ValueError, diagnostic):
                    build_package(source, None, destination, script_templates=[{**specification, **update}])
                self.assertFalse(destination.exists())

    def test_name_stripping_preserves_executable_and_script_template_contracts(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "verify.fth"
            source.write_text(": verify ( value -- result ) 1+ ;\nexport verify\n")
            (root / "lock.fth").write_text(": lock ( -- script ) bsv-empty op-reserved op-1 ;\n")
            template = {"name": "fixture", "source": "lock.fth", "entry": "lock", "storage_tag": "TESTSLOT"}
            document = {"schema": "4thgraph.build-request/1", "kind": "wasm", "source": source.name}
            requests = {}
            for variant, options in (("default", {}), ("stripped", {"strip_wasm_names": True})):
                path = root / f"{variant}.json"
                path.write_text(json.dumps({**document, "options": {"script_templates": [template], **options}}))
                requests[variant] = {"build": path.name}

            comparison = root / "comparison.json"
            comparison.write_text(json.dumps({"schema": "4thgraph.compare-request/1", "baseline": "default",
                                               "variants": requests}))
            bundles = root / "bundles"
            status, report = invoke(["compare", str(comparison), "--output", str(bundles)])
            self.assertEqual(status, 0, report)
            self.assertNotIn("wasm_options", report["variants"]["default"])
            self.assertEqual(report["variants"]["stripped"]["wasm_options"], {"strip_names": True})
            artifacts = report["comparisons"]["stripped"]["artifacts"]
            self.assertLess(artifacts["wasm"]["delta_bytes"], 0)
            for name in ("abi", "template:fixture:script", "template:fixture:slots", "template:fixture:compressed"):
                self.assertEqual(artifacts[name]["status"], "unchanged")

            stripped = (bundles / "stripped" / "contract.wasm").read_bytes()
            cli = root / "direct"
            status, receipt = invoke(["build", str(source), "--kind", "wasm", "--strip-wasm-names",
                                      "--output", str(cli)])
            self.assertEqual(status, 0, receipt)
            self.assertEqual(stripped, (cli / "contract.wasm").read_bytes())
            self.assertEqual(receipt["package"]["wasm_options"], {"strip_names": True})
            engine = wasmtime.Engine()
            store = wasmtime.Store(engine)
            module = wasmtime.Module(engine, stripped)
            exports = wasmtime.Instance(store, module, []).exports(store)
            self.assertEqual(exports["verify"](store, 41), 42)

    def test_one_request_publishes_wasm_and_script_template_with_slots(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "wasm").mkdir()
            (root / "contract").mkdir()
            (root / "wasm" / "main.fth").write_text(": verify ( -- flag ) true ;\nexport verify\n")
            included = root / "contract" / "fragment.fth"
            included.write_text(": data ( script -- script ) bytes-hex 50 bsv-push op-drop ;\n")
            source = root / "contract" / "main.fth"
            source.write_text("REQUIRE fragment.fth\n: lock ( -- script ) bsv-empty op-reserved data op-reserved ;\n")
            templates = [{"name": "fixture", "source": "contract/main.fth", "entry": "lock",
                          "storage_tag": "TESTSLOT"}]
            document = {"schema": "4thgraph.build-request/1", "source": "wasm/main.fth", "kind": "wasm",
                        "options": {"script_templates": templates}}
            request = root / "request.json"
            request.write_text(json.dumps(document))
            destination = root / "build"
            args = ["build", "--request", str(request), "--output", str(destination)]
            status, receipt = invoke(args)
            self.assertEqual(status, 0, receipt)
            self.assertEqual({path.name for path in destination.iterdir()}, {
                "abi.json", "contract.wasm", "fixture.script", "fixture.slots.json", "fixture.zlib", "manifest.json",
            })
            manifest = json.loads((destination / "manifest.json").read_bytes())
            script = (destination / "fixture.script").read_bytes()
            self.assertEqual(script, bytes.fromhex("5001507550"))
            canonical = pack("<8sII", b"TESTSLOT", len(script), 2) + script + pack("<II", 0, 4)
            self.assertEqual(zlib.decompress((destination / "fixture.zlib").read_bytes()), canonical)
            self.assertEqual(manifest["script_templates"]["fixture"], {
                "source": "../contract/main.fth", "source_sha256": sha256(source.read_bytes()).hexdigest(),
                "includes": {"fragment.fth": sha256(included.read_bytes()).hexdigest()},
                "entry": "lock", "script": "fixture.script", "slots": "fixture.slots.json",
                "compressed": "fixture.zlib", "storage_tag": "TESTSLOT", "template_sha256": sha256(canonical).hexdigest(),
            })
            self.assertEqual(json.loads((destination / "fixture.slots.json").read_bytes()), {
                "schema": "4thgraph.script-template-slots/1", "script_sha256": sha256(script).hexdigest(),
                "offsets": [0, 4],
            })
            for name in ("fixture.script", "fixture.slots.json", "fixture.zlib"):
                self.assertEqual(manifest["artifacts"][name]["sha256"], sha256((destination / name).read_bytes()).hexdigest())

            unpublished = root / "failed"
            templates.append({**templates[0], "name": "broken", "entry": "missing"})
            request.write_text(json.dumps(document))
            status, receipt = invoke([*args[:-1], str(unpublished)])
            self.assertEqual(status, 2, receipt)
            self.assertFalse(unpublished.exists())
