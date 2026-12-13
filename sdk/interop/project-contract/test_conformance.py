"""Run the same inert template profile in the current Python/Node WASI host."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.bsv.transaction import Output, Transaction
from fourthgraph.workflow.project_contract import ABI, ContractError, ProjectContract

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
TEMPLATE = "sdk-abi-fixture@1.0.0"
PREVOUT = {"outpoint": "00" * 36, "amount": 0, "lock": "6a02aabb"}


def package(path, module):
    path.mkdir()
    def artifact(name, payload):
        (path / name).write_bytes(payload)
        return {"file": name, "sha256": sha256(payload).hexdigest()}

    manifest = {
        "abi": ABI, "profile": "sdk-abi-fixture", "template_version": "1.0.0",
        "role": "holder", "paths": {}, "optional_exports": ["build_script_pubkey"],
        "parameters": [{"name": "tag", "offset": 2, "length": 2}],
        "module": artifact("template.wasm", module.read_bytes()),
        "script": artifact("template.script", bytes.fromhex("6a020000")),
        "listing": artifact("template.asm", b"OP_RETURN PUSH(2) 0000\n"),
        "fixtures": artifact("cases.json", b"{}"),
    }
    raw = json.dumps(manifest, sort_keys=True).encode()
    (path / "manifest.json").write_bytes(raw)
    return ProjectContract(path / "manifest.json", sha256(raw).hexdigest())


def build(root, cargo_toolchain):
    go_module = root / "go.wasm"
    env = {**os.environ, "GOOS": "wasip1", "GOARCH": "wasm", "CGO_ENABLED": "0",
           "GOPROXY": "off", "GOTOOLCHAIN": "local", "GOWORK": "off"}
    subprocess.run(
        ["go", "build", "-trimpath", "-buildvcs=false", "-buildmode=c-shared",
         "-ldflags=-buildid=", "-o", go_module, HERE / "go.go"],
        cwd=ROOT / "sdk/go", env=env, check=True,
    )
    rust_target = root / "rust-target"
    cargo = ["cargo"] + (["+" + cargo_toolchain] if cargo_toolchain else [])
    subprocess.run(
        [*cargo, "build", "--offline", "--locked", "--release", "--target", "wasm32-wasip1",
         "--manifest-path", HERE / "rust/Cargo.toml", "--target-dir", rust_target],
        cwd=ROOT, check=True,
    )
    return go_module, rust_target / "wasm32-wasip1/release/project_contract_conformance.wasm"


class Conformance(unittest.TestCase):
    def test_public_host_constructs_and_recognizes_same_bytes(self):
        for tag in ("aabb", "00ff"):
            for language, guest in self.guests.items():
                with self.subTest(language=language, tag=tag):
                    lock = guest.build_script_pubkey(TEMPLATE, {"tag": tag})
                    self.assertEqual(lock.hex(), "6a02" + tag)
                    tx = Transaction(inputs=(), outputs=(Output(0, lock), Output(1, lock)))
                    self.assertEqual(guest.recognize(tx, 0), {"status": "Match", "parameters": tag})
                    self.assertEqual(guest.recognize(tx, 1), {"status": "NoMatch"})

    def test_public_host_checks_template_and_slots(self):
        for guest in self.guests.values():
            for name, params, status in (
                ("other@1.0.0", {"tag": "aabb"}, "UnknownTemplate"),
                (TEMPLATE, {"other": "aabb"}, "InvalidParameters"),
                (TEMPLATE, {"tag": "aa"}, "InvalidParameters"),
            ):
                with self.assertRaises(ContractError) as caught:
                    guest.build_script_pubkey(name, params)
                self.assertEqual(caught.exception.status, status)

    def test_raw_dispatch_has_shared_statuses_without_fallback(self):
        cases = (
            ("build_script_pubkey", {"template": TEMPLATE, "params": {"tag": "AABB"}},
             {"status": "Built", "script_pubkey": "6a02aabb"}),
            ("build_script_pubkey", {"template": "other@1.0.0", "params": {"tag": "aabb"}},
             {"status": "UnknownTemplate", "detail": "unapproved template"}),
            ("build_script_pubkey", {"template": TEMPLATE, "params": {"tag": "aa"}},
             {"status": "InvalidParameters", "detail": "missing or incorrectly sized field"}),
            ("build_script_pubkey", {"template": TEMPLATE, "params": {"tag": "zz"}},
             {"status": "InvalidRequest", "detail": "invalid JSON request"}),
            ("recognize", {"prevout": PREVOUT, "extra": 1},
             {"status": "InvalidRequest", "detail": "invalid JSON request"}),
            ("recognize", {"prevout": {**PREVOUT, "outpoint": "00"}},
             {"status": "MissingContext", "detail": "actual prevout outpoint, amount, and lock are required"}),
            ("recognize", {"prevout": {**PREVOUT, "lock": "5102aabb"}},
             {"status": "NoMatch"}),
            ("prepare_spend", {"prevout": PREVOUT},
             {"status": "MissingContext", "detail": "spend requires a candidate and input index"}),
        )
        no_spend = {
            "prevout": PREVOUT, "input_index": 0,
            "transaction": {"version": 1, "inputs": [{"outpoint": PREVOUT["outpoint"],
                                                     "script": "", "sequence": 0}]},
        }
        cases += tuple(
            (method, no_spend, {"status": "UnsupportedPath", "detail": "template package has no spend paths"})
            for method in ("prepare_spend", "build_script_sig")
        )
        for method, request, expected in cases:
            for language, guest in self.guests.items():
                with self.subTest(language=language, method=method, request=request):
                    self.assertEqual(guest.call(method, request), expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rust-toolchain", help="select an installed compiler with a matching wasm32-wasip1 target")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="project-contract-conformance-") as directory:
        root = Path(directory)
        go, rust = build(root, args.rust_toolchain)
        Conformance.guests = {name: package(root / name, module)
                              for name, module in (("go", go), ("rust", rust))}
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(Conformance)
        return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
