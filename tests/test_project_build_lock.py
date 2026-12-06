"""Exercise Script construction with a canonical-only contract reactor."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.workflow.project_contract import ABI, ContractError, ProjectContract, validated_template_slots
from tools import build_project_contract as builder

ROOT = Path(__file__).resolve().parents[1]
SLOTS = [{"name": "first", "offset": 1, "length": 1}, {"name": "second", "offset": 4, "length": 2}]
SCRIPT = "0100750200007551"
TEMPLATE = "abi-fixture@1"
PARAMS = {"first": "11", "second": "aabb"}
REACTOR = """package main

import "github.com/linzhm/4thGraph/sdk/go/contractabi"

var template = contractabi.TemplateConfig{
    Template: "abi-fixture@1",
    Script: contractabi.Bytes{1, 0, 0x75, 2, 0, 0, 0x75, 0x51},
    Slots: []contractabi.TemplateSlot{{Name: "first", Offset: 1, Length: 1}, {Name: "second", Offset: 4, Length: 2}},
}

type fixture struct{}

func (fixture) Recognize(contractabi.Request) contractabi.Result {
    return contractabi.Result{Status: "Match"}
}

func (fixture) Prepare(r contractabi.Request) contractabi.Result {
    p, err := contractabi.AllPreimage(r, r.Prevout.Lock)
    if err != nil {
        return contractabi.Fail("CandidateMismatch", err.Error())
    }
    return contractabi.Result{Status: "Prepared", Prepared: p}
}

func (fixture) BuildScriptSig(contractabi.Request, *contractabi.Prepared) contractabi.Result {
    empty := contractabi.Bytes{}
    return contractabi.Result{Status: "Built", ScriptSig: &empty}
}

//go:wasmexport build_script_pubkey
func buildScriptPubkey(n uint32) uint64 { return contractabi.BuildScriptPubkey(template, n) }

//go:wasmexport recognize
func recognize(n uint32) uint64 { return contractabi.Run(fixture{}, "recognize", n) }

//go:wasmexport prepare_spend
func prepare(n uint32) uint64 { return contractabi.Run(fixture{}, "prepare_spend", n) }

//go:wasmexport build_script_sig
func buildScriptSig(n uint32) uint64 { return contractabi.BuildScriptSig(fixture{}, n) }

func main() {}
"""


def approved(directory):
    manifest = directory / "manifest.json"
    return ProjectContract(manifest, sha256(manifest.read_bytes()).hexdigest())


class TemplateSlotTests(unittest.TestCase):
    def test_invalid_slot_names_ranges_and_overlaps(self):
        self.assertEqual(validated_template_slots(list(reversed(SLOTS)), 8), SLOTS)
        for malformed in (
            [SLOTS[0], dict(SLOTS[1], name="first")],
            [SLOTS[0], dict(SLOTS[1], offset=1)],
            [dict(SLOTS[0], offset=True)],
            [dict(SLOTS[0], length=8)],
        ):
            with self.subTest(slots=malformed), self.assertRaises(ContractError):
                validated_template_slots(malformed, 8)


@unittest.skipUnless(os.environ.get("GO") and shutil.which("node"), "requires Go WASI and Node.js")
class ScriptPubKeyBuilderTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "sdk").mkdir()
        (self.root / "sdk/go").symlink_to(ROOT / "sdk/go", target_is_directory=True)
        self.config = self.root / "projects/abi-fixture/contract"
        self.config.mkdir(parents=True)
        spec = {"profile": "abi-fixture", "template_version": "1", "module": "holder.wasm",
                "parameters": SLOTS, "optional_exports": ["build_script_pubkey"],
                "paths": {"ordinary": {"script_code_offset": 0, "mode": 65, "signatures": 0}}}
        (self.config / "project.json").write_text(json.dumps(spec))
        (self.config / "build_script.py").write_text(
            f"def build():\n    return bytes.fromhex({SCRIPT!r}), {{'template_parameters': {SLOTS!r}}}\n")
        (self.config / "cases.json").write_text("[]\n")
        (self.config / "main.go").write_text(REACTOR)

    def compile(self, name):
        with patch.object(builder, "ROOT", self.root):
            builder.build("abi-fixture", self.root / name)
        return approved(self.root / name)

    def test_canonical_builders_and_independent_candidate_checks(self):
        host = self.compile("one")
        other = self.compile("two")
        self.assertEqual(host.digest, other.digest)
        self.assertEqual(host.package["abi"], ABI)
        lock = host.build_script_pubkey(TEMPLATE, PARAMS)
        self.assertEqual(lock.hex(), "01117502aabb7551")
        self.assertEqual(host.build_script_pubkey(TEMPLATE, dict(PARAMS, first="22")).hex(), "01227502aabb7551")
        self.assertEqual(host.call("build_script_pubkey", {"template": TEMPLATE, "params": PARAMS}),
                         {"status": "Built", "script_pubkey": lock.hex()})
        self.assertEqual(host.call("build_script_pubkey", {
            "template": TEMPLATE, "params": dict(PARAMS, first=42),
        })["status"], "InvalidRequest")
        for template, params, status in (
            ("other", PARAMS, "UnknownTemplate"),
            (TEMPLATE, {"first": "11"}, "InvalidParameters"),
            (TEMPLATE, dict(PARAMS, second="aa bb"), "InvalidParameters"),
        ):
            with self.subTest(params=params), self.assertRaises(ContractError) as error:
                host.build_script_pubkey(template, params)
            self.assertEqual(error.exception.status, status)
        with patch.object(host, "call", return_value={"status": "Built", "lock": lock.hex()}):
            with self.assertRaises(ContractError) as error:
                host.build_script_pubkey(TEMPLATE, PARAMS)
            self.assertEqual(error.exception.status, "InvalidResult")

        parent = Transaction((Input(b"\x13" * 32, 0),), (Output(1000, lock),))
        candidate = Transaction((Input(parent.txid_wire(), 0),), (Output(900, b"\x51"),))
        self.assertEqual(host.recognize(parent, 0)["status"], "Match")
        prepared = host.prepare(parent, candidate, 0, "ordinary")
        request = {**host.request(parent, candidate, 0, "ordinary"), "prepared": prepared}
        self.assertEqual(host.call("build_script_sig", request), {"status": "Built", "script_sig": ""})
        self.assertEqual(host.build_script_sig(parent, candidate, 0, "ordinary"), b"")
        self.assertEqual(host.call("build_script_sig", {**request, "prepared": dict(prepared, digest="00" * 32)})["status"],
                         "CandidateMismatch")
        for legacy in ("build_lock", "assemble_unlock"):
            with self.subTest(legacy=legacy), self.assertRaises(ContractError) as error:
                host.call(legacy, request)
            self.assertEqual(error.exception.status, "InvalidRequest")

    def test_host_compares_module_script_pubkey_to_approved_template(self):
        (self.config / "main.go").write_text(REACTOR.replace("0x75, 0x51}", "0x75, 0x52}"))
        host = self.compile("different-script-pubkey")
        self.assertEqual(host.call("build_script_pubkey", {"template": TEMPLATE, "params": PARAMS}),
                         {"status": "Built", "script_pubkey": "01117502aabb7552"})
        with self.assertRaisesRegex(ContractError, "differs from approved template") as error:
            host.build_script_pubkey(TEMPLATE, PARAMS)
        self.assertEqual(error.exception.status, "InvalidResult")

    def test_missing_required_exports_have_no_alias(self):
        for required, legacy in (("prepare_spend", "construct_lock"), ("build_script_sig", "assemble_unlock")):
            with self.subTest(required=required):
                (self.config / "main.go").write_text(
                    REACTOR.replace(f"//go:wasmexport {required}", f"//go:wasmexport {legacy}"))
                host = self.compile(f"missing-{required}")
                with self.assertRaises(ContractError) as error:
                    host.build_script_pubkey(TEMPLATE, PARAMS)
                self.assertEqual(error.exception.status, "ModuleFailure")

    def test_declared_optional_builder_requires_its_export(self):
        (self.config / "main.go").write_text(
            REACTOR.replace("//go:wasmexport build_script_pubkey", "//go:wasmexport build_lock"))
        host = self.compile("missing-script-pubkey")
        with self.assertRaises(ContractError) as error:
            host.build_script_pubkey(TEMPLATE, PARAMS)
        self.assertEqual(error.exception.status, "UnsupportedCapability")
        self.assertIn("module does not export build_script_pubkey", str(error.exception))

        manifest = self.root / "missing-script-pubkey" / "manifest.json"
        package = json.loads(manifest.read_bytes())
        package.pop("optional_exports")
        manifest.write_text(json.dumps(package))
        with self.assertRaises(ContractError) as error:
            approved(manifest.parent).build_script_pubkey(TEMPLATE, PARAMS)
        self.assertEqual(error.exception.status, "UnsupportedCapability")
        self.assertIn("manifest does not declare build_script_pubkey", str(error.exception))

        package["optional_exports"] = ["build_script_sig"]
        manifest.write_text(json.dumps(package))
        with self.assertRaises(ContractError) as error:
            approved(manifest.parent)
        self.assertEqual(error.exception.status, "InvalidManifest")
