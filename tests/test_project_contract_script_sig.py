"""Test the project ScriptSig builder and replayable CLI receipts."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import script_operations
from fourthgraph.bsv.transaction import Transaction
from fourthgraph.workflow.project_contract import ContractError, ProjectContract
from tools.build_project_contract import build
from tools.verify_project_contract import settlement_inputs, settlement_witness, test_keys as fixture_keys


ROOT = Path(__file__).resolve().parents[1]
ARCHIVED_CONTRACTS = (
    ("pels-counter", "v0.1.0"),
    ("p2pkh-r1", "v0.6.0"),
    ("p2pkh-p384", "v0.3.0"),
)


def _host(directory):
    manifest = directory / "manifest.json"
    return ProjectContract(manifest, sha256(manifest.read_bytes()).hexdigest())


def _check_native(parent, spend, *, activation=2, spent=4, created=3):
    try:
        engine = chain_metadata()
    except ImportError as error:
        raise unittest.SkipTest("requires pinned chain-gang") from error
    if engine["commit"] != CONTEXT_PIN:
        raise unittest.SkipTest("requires pinned chain-gang")
    from fourthgraph.bsv.chain_gang import validate_at_heights

    validate_at_heights(spend, (parent,), activation_height=activation, spend_height=spent,
                        utxo_heights=(created,))


class ScriptSigDiagnosticTests(unittest.TestCase):
    def test_malformed_manifest_has_a_json_diagnostic(self):
        with TemporaryDirectory() as scratch:
            path = Path(scratch) / "manifest.json"
            for malformed in ({"paths": []}, {"paths": {}, "signer": None}):
                with self.subTest(manifest=malformed):
                    raw = json.dumps({"abi": "4thgraph.project-contract", **malformed}).encode()
                    path.write_bytes(raw)
                    result = subprocess.run(
                        [sys.executable, "-m", "fourthgraph.cli", "project-contract", "build-script-sig", str(path),
                         "--approved-sha256", sha256(raw).hexdigest(), "--request", "-"],
                        cwd=ROOT, input="{}", capture_output=True, text=True, timeout=30,
                    )
                    self.assertEqual(result.returncode, 2, result.stderr)
                    diagnostic = json.loads(result.stdout)
                    self.assertEqual(diagnostic["schema"], "4thgraph.script-sig-build/1")
                    self.assertEqual(diagnostic["status"], "failed")
                    self.assertEqual(diagnostic["diagnostic"]["code"], "InvalidManifest")


@unittest.skipUnless(os.environ.get("GO") and shutil.which("node"), "requires GO and the WASI runtime")
class SettlementScriptSigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = TemporaryDirectory()
        cls.addClassCleanup(scratch.cleanup)
        cls.directory = Path(scratch.name)
        cls.manifest = cls.directory / "settlement" / "manifest.json"
        build("workflow-examples", cls.manifest.parent)
        cls.host = _host(cls.manifest.parent)
        cls.paths, cls.parent, cls.candidate = settlement_inputs(cls.manifest, cls.host)

    def _request(self, path):
        return {
            "schema": "4thgraph.script-sig-request/1",
            "parent_hex": self.parent.serialize().hex(),
            "transaction_hex": self.candidate.serialize().hex(),
            "input_index": 0,
            "path": path,
            "authorizations": [],
            "chronicle_active": path == "otda",
        }

    def _cli(self, action, option, path, *, content=None):
        result = subprocess.run(
            [sys.executable, "-m", "fourthgraph.cli", "project-contract", action, str(self.manifest),
             "--approved-sha256", self.host.digest, option, str(path)],
            cwd=ROOT, input=content, capture_output=True, text=True, timeout=30,
        )
        self.assertTrue(result.stdout, result.stderr)
        return result.returncode, json.loads(result.stdout)

    def test_wasm_builder_matches_both_reference_witnesses_and_spends(self):
        self.assertNotIn("build_script_sig", self.host.optional_exports)
        for path in self.paths:
            with self.subTest(path=path):
                context = {"chronicle_active": path == "otda"}
                prepared = self.host.prepare(self.parent, self.candidate, 0, path, **context)
                request = self.host.request(self.parent, self.candidate, 0, path, **context)
                expected = settlement_witness(self.host, path, self.parent, self.candidate)
                self.assertEqual(self.host.call("build_script_sig", {
                    **request, "prepared": prepared, "authorizations": [],
                }), {"status": "Built", "script_sig": expected.hex()})
                with patch.object(self.host, "call", wraps=self.host.call) as call:
                    unlock = self.host.build_script_sig(self.parent, self.candidate, 0, path, **context)
                    self.assertEqual(call.call_args.args[0], "build_script_sig")
                self.assertEqual(unlock, expected)
                _check_native(self.parent, self.candidate.with_script(0, unlock))

    def test_rejects_unexpected_authorization_and_mismatched_preparation(self):
        with self.assertRaises(ContractError) as rejected:
            self.host.build_script_sig(self.parent, self.candidate, 0, "bip143", authorizations=(b"\x01",))
        self.assertEqual(rejected.exception.status, "InvalidAuthorization")

        prepared = self.host.prepare(self.parent, self.candidate, 0, "bip143")
        request = self.host.request(self.parent, self.candidate, 0, "bip143")
        result = self.host.call("build_script_sig", {
            **request, "prepared": {**prepared, "digest": "00" * 32}, "authorizations": [],
        })
        self.assertEqual(result["status"], "CandidateMismatch")
        self.assertNotIn("script_sig", result)

    def test_cli_replays_file_and_stdin_for_both_paths(self):
        identity = {
            "manifest_sha256": self.host.digest,
            "module_sha256": self.host.package["module"]["sha256"],
        }
        for path in self.paths:
            with self.subTest(path=path):
                request = self._request(path)
                request_file = self.directory / "request.json"
                receipt_file = self.directory / "script-sig-receipt.json"
                request_file.write_text(json.dumps(request), encoding="utf-8")
                request_source = request_file if path == "bip143" else "-"
                status, receipt = self._cli("build-script-sig", "--request", request_source,
                                            content=json.dumps(request) if request_source == "-" else None)
                self.assertEqual((status, receipt), (0, {
                    "schema": "4thgraph.script-sig-build/1", "status": "built", **identity,
                    "request": request,
                    "script_sig": settlement_witness(self.host, path, self.parent, self.candidate).hex(),
                }))
                # Replay binds the JSON values and the raw Script bytes.
                reordered_receipt = {key: receipt[key] for key in reversed(receipt)}
                receipt_file.write_text(json.dumps(reordered_receipt, indent=2), encoding="utf-8")
                receipt_source = "-" if path == "bip143" else receipt_file
                self.assertEqual(self._cli("verify-script-sig", "--receipt", receipt_source,
                                           content=json.dumps(reordered_receipt) if receipt_source == "-" else None), (0, {
                    "schema": "4thgraph.script-sig-verification/1", "status": "verified", **identity,
                }))

                for changed in ({"script_sig": "00" + receipt["script_sig"][2:]}, {"module_sha256": "00" * 32}):
                    with self.subTest(changed=tuple(changed)):
                        status, result = self._cli("verify-script-sig", "--receipt", "-",
                                                   content=json.dumps({**receipt, **changed}))
                        self.assertEqual((status, result["status"], result["diagnostic"]["code"]),
                                         (2, "failed", "ReceiptMismatch"))


@unittest.skipUnless(os.environ.get("GO") and shutil.which("node"), "requires GO and the WASI runtime")
class ArchivedScriptSigTests(unittest.TestCase):
    def test_current_modules_reproduce_archived_locks_and_signed_transactions(self):
        with TemporaryDirectory() as scratch:
            for project, version in ARCHIVED_CONTRACTS:
                archive = ROOT / "projects" / project / "versions" / version / "contract"
                output = Path(scratch) / project
                with self.subTest(project=project):
                    build(project, output)
                    host = _host(output)
                    self.assertEqual(host.template, (archive / "template.script").read_bytes())
                    receipt = json.loads((archive / "receipt.json").read_bytes())
                    for step in receipt["steps"]:
                        self._reproduce_step(host, receipt, step)

    def _reproduce_step(self, host, receipt, step):
        path = receipt["path"]
        pubkey = bytes.fromhex(receipt["public_key"] or "")
        parent = Transaction.parse(bytes.fromhex(step["parent_tx"]))
        signed = Transaction.parse(bytes.fromhex(step["raw_tx"]))
        candidate = signed.with_script(0, b"")
        authorizations = ()
        if receipt["profile"] == "p2pkh-r1":
            _, _, signature, _, _ = script_operations(signed.inputs[0].script)
            self.assertEqual(signature[0], 64)
            authorizations = (signature[1:],)
        elif receipt["profile"] == "p2pkh-p384":
            # The P-384 witness commits to r and inverse s. Use the deterministic test fixture's DER signature.
            fixed_key, _, sign = fixture_keys(False, host.package["fixture"])
            self.assertEqual(fixed_key, pubkey)
            prepared = host.prepare(parent, candidate, 0, path, pubkey)
            authorizations = (sign(bytes.fromhex(prepared["digest"])),)
        unlock = host.build_script_sig(parent, candidate, 0, path, pubkey, authorizations=authorizations)
        reconstructed = candidate.with_script(0, unlock)
        self.assertEqual(reconstructed.serialize().hex(), step["raw_tx"])
        _check_native(parent, reconstructed, activation=receipt["activation_height"],
                      spent=receipt["spend_height"], created=receipt["utxo_height"])
        if authorizations:
            raw, = authorizations
            altered = raw[:-1] + bytes((raw[-1] ^ 1,))
            with self.assertRaises(ContractError) as rejected:
                host.build_script_sig(parent, candidate, 0, path, pubkey, authorizations=(altered,))
            self.assertEqual(rejected.exception.status, "InvalidAuthorization")
