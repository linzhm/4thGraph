"""Exercise optional v1 construction with a synthetic contract reactor."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.workflow.project_contract import ContractError, ProjectContract, validated_template_slots
from tools import build_project_contract as builder

ROOT = Path(__file__).resolve().parents[1]
LEGACY = ROOT / "projects/pels-counter/versions/v0.1.0/contract"
SLOTS = [{"name": "first", "offset": 1, "length": 1}, {"name": "second", "offset": 4, "length": 2}]
SCRIPT = "0100750200007551"
TEMPLATE = "abi-fixture@1"
PARAMS = {"first": "11", "second": "aabb"}
REACTOR = """package main

import (
    _ "embed"
    "github.com/linzhm/4thGraph/sdk/go/contractabi"
)

//go:embed lock-template.json
var template []byte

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

func (fixture) Assemble(contractabi.Request, *contractabi.Prepared) contractabi.Result {
    empty := contractabi.Bytes{}
    return contractabi.Result{Status: "Assembled", Unlock: &empty}
}

//go:wasmexport build_lock
func buildLock(n uint32) uint64 { return contractabi.BuildLock(template, n) }

//go:wasmexport recognize
func recognize(n uint32) uint64 { return contractabi.Run(fixture{}, "recognize", n) }

//go:wasmexport prepare_spend
func prepare(n uint32) uint64 { return contractabi.Run(fixture{}, "prepare_spend", n) }

//go:wasmexport assemble_unlock
func assemble(n uint32) uint64 { return contractabi.Run(fixture{}, "assemble_unlock", n) }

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
class BuildLockTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "sdk").mkdir()
        (self.root / "sdk/go").symlink_to(ROOT / "sdk/go", target_is_directory=True)
        self.config = self.root / "projects/abi-fixture/contract"
        self.config.mkdir(parents=True)
        spec = {"profile": "abi-fixture", "template_version": "1", "module": "holder.wasm",
                "parameters": SLOTS, "optional_exports": ["build_lock"],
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

    def test_construct_lock_and_preserve_candidate_binding(self):
        host = self.compile("one")
        other = self.compile("two")
        self.assertEqual(host.digest, other.digest)
        lock = host.build_lock(TEMPLATE, PARAMS)
        self.assertEqual(lock.hex(), "01117502aabb7551")
        self.assertEqual(host.build_lock(TEMPLATE, dict(PARAMS, first="22")).hex(), "01227502aabb7551")
        self.assertEqual(host.call("build_lock", {"template": TEMPLATE, "params": dict(PARAMS, first=42)})["status"],
                         "InvalidRequest")
        for template, params, status in (
            ("other", PARAMS, "UnknownTemplate"),
            (TEMPLATE, {"first": "11"}, "InvalidParameters"),
            (TEMPLATE, dict(PARAMS, second="aa bb"), "InvalidParameters"),
        ):
            with self.subTest(params=params), self.assertRaises(ContractError) as error:
                host.build_lock(template, params)
            self.assertEqual(error.exception.status, status)
        with patch.object(host, "call", return_value={"status": "Built", "lock": SCRIPT}):
            with self.assertRaises(ContractError) as error:
                host.build_lock(TEMPLATE, PARAMS)
            self.assertEqual(error.exception.status, "InvalidResult")

        parent = Transaction((Input(b"\x13" * 32, 0),), (Output(1000, lock),))
        candidate = Transaction((Input(parent.txid_wire(), 0),), (Output(900, b"\x51"),))
        self.assertEqual(host.recognize(parent, 0)["status"], "Match")
        prepared = host.prepare(parent, candidate, 0, "ordinary")
        request = {**host.request(parent, candidate, 0, "ordinary"), "prepared": prepared}
        self.assertEqual(host.call("assemble_unlock", request)["status"], "Assembled")
        self.assertEqual(host.call("assemble_unlock", {**request, "prepared": dict(prepared, digest="00" * 32)})["status"],
                         "CandidateMismatch")

    def test_optional_export_cannot_replace_prepare_spend(self):
        (self.config / "main.go").write_text(REACTOR.replace("//go:wasmexport prepare_spend", "//go:wasmexport construct_lock"))
        host = self.compile("missing-prepare")
        with self.assertRaises(ContractError) as error:
            host.build_lock(TEMPLATE, PARAMS)
        self.assertEqual(error.exception.status, "ModuleFailure")

    def test_legacy_optional_capability(self):
        with self.assertRaises(ContractError) as error:
            approved(LEGACY).build_lock("pels-counter@0.1.0", {})
        self.assertEqual(error.exception.status, "UnsupportedCapability")
        old = self.root / "legacy"
        shutil.copytree(LEGACY, old)
        manifest = old / "manifest.json"
        spec = json.loads(manifest.read_bytes())
        spec["optional_exports"] = ["build_lock"]
        manifest.write_text(json.dumps(spec))
        params = {slot["name"]: "00" * slot["length"] for slot in spec["parameters"]}
        with self.assertRaises(ContractError) as error:
            approved(old).build_lock(spec["profile"] + "@" + spec["template_version"], params)
        self.assertEqual(error.exception.status, "UnsupportedCapability")
