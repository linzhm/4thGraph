"""Test the optional project scriptSig export and replayable CLI receipts."""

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
from tools.verify_project_contract import settlement_inputs, settlement_witness


ROOT = Path(__file__).resolve().parents[1]
ARCHIVED_CONTRACTS = (
    ROOT / "projects/pels-counter/versions/v0.1.0/contract",
    ROOT / "projects/p2pkh-r1/versions/v0.6.0/contract",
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

    def test_new_wasm_export_matches_both_legacy_witnesses_and_spends(self):
        self.assertIn("build_script_sig", self.host.optional_exports)
        for path in self.paths:
            with self.subTest(path=path):
                context = {"chronicle_active": path == "otda"}
                prepared = self.host.prepare(self.parent, self.candidate, 0, path, **context)
                request = self.host.request(self.parent, self.candidate, 0, path, **context)
                legacy = self.host.call("assemble_unlock", {
                    **request, "prepared": prepared, "authorizations": [],
                })
                self.assertEqual(legacy["status"], "Assembled")
                with patch.object(self.host, "call", wraps=self.host.call) as call:
                    unlock = self.host.build_script_sig(self.parent, self.candidate, 0, path, **context)
                    self.assertEqual(call.call_args.args[0], "build_script_sig")
                self.assertEqual(unlock, bytes.fromhex(legacy["unlock"]))
                self.assertEqual(unlock, settlement_witness(self.host, path, self.parent, self.candidate))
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
                receipt_file.write_text(json.dumps(receipt), encoding="utf-8")
                receipt_source = "-" if path == "bip143" else receipt_file
                self.assertEqual(self._cli("verify-script-sig", "--receipt", receipt_source,
                                           content=json.dumps(receipt) if receipt_source == "-" else None), (0, {
                    "schema": "4thgraph.script-sig-verification/1", "status": "verified", **identity,
                }))

                for changed in ({"script_sig": "00" + receipt["script_sig"][2:]}, {"module_sha256": "00" * 32}):
                    with self.subTest(changed=tuple(changed)):
                        status, result = self._cli("verify-script-sig", "--receipt", "-",
                                                   content=json.dumps({**receipt, **changed}))
                        self.assertEqual((status, result["status"], result["diagnostic"]["code"]),
                                         (2, "failed", "ReceiptMismatch"))


@unittest.skipUnless(shutil.which("node"), "requires the WASI runtime")
class ArchivedScriptSigTests(unittest.TestCase):
    def test_declared_capability_requires_a_matching_export(self):
        source = ARCHIVED_CONTRACTS[0]
        legacy = _host(source)
        receipt = json.loads((source / "receipt.json").read_bytes())
        step = receipt["steps"][0]
        parent = Transaction.parse(bytes.fromhex(step["parent_tx"]))
        candidate = Transaction.parse(bytes.fromhex(step["raw_tx"])).with_script(0, b"")
        path = receipt["path"]
        self.assertEqual(legacy.call("build_script_sig", {})["status"], "UnsupportedCapability")
        with TemporaryDirectory() as scratch:
            directory = Path(scratch) / "contract"
            shutil.copytree(source, directory)
            manifest = directory / "manifest.json"
            package = json.loads(manifest.read_bytes())
            package.setdefault("optional_exports", []).append("build_script_sig")
            manifest.write_text(json.dumps(package), encoding="utf-8")
            host = _host(directory)
            with self.assertRaises(ContractError) as rejected:
                host.build_script_sig(parent, candidate, 0, path)
            self.assertEqual(rejected.exception.status, "UnsupportedCapability")
            self.assertIn("module does not export build_script_sig", str(rejected.exception))

    def test_legacy_fallback_preserves_counter_and_owner_witnesses(self):
        for directory in ARCHIVED_CONTRACTS:
            host = _host(directory)
            self.assertNotIn("build_script_sig", host.optional_exports)
            receipt = json.loads((directory / "receipt.json").read_bytes())
            pubkey = bytes.fromhex(receipt["public_key"] or "")
            for step in receipt["steps"]:
                with self.subTest(profile=receipt["profile"], txid=step["txid"]):
                    parent = Transaction.parse(bytes.fromhex(step["parent_tx"]))
                    signed = Transaction.parse(bytes.fromhex(step["raw_tx"]))
                    candidate = signed.with_script(0, b"")
                    expected = signed.inputs[0].script
                    authorizations = ()
                    if pubkey:
                        # The archived ordinary R1 witness carries preimage, pubkey, raw r||s, inverse and OP_0.
                        _, _, signature, _, _ = script_operations(expected)
                        self.assertEqual(signature[0], 64)
                        authorizations = (signature[1:],)
                    with patch.object(host, "call", wraps=host.call) as call:
                        unlock = host.build_script_sig(parent, candidate, 0, receipt["path"], pubkey,
                                                       authorizations=authorizations)
                        self.assertEqual(call.call_args.args[0], "assemble_unlock")
                    self.assertEqual(unlock, expected)
                    _check_native(parent, candidate.with_script(0, unlock), activation=receipt["activation_height"],
                                  spent=receipt["spend_height"], created=receipt["utxo_height"])
                    if authorizations:
                        raw, = authorizations
                        altered = raw[:-1] + bytes((raw[-1] ^ 1,))
                        with self.assertRaises(ContractError) as rejected:
                            host.build_script_sig(parent, candidate, 0, receipt["path"], pubkey,
                                                  authorizations=(altered,))
                        self.assertEqual(rejected.exception.status, "InvalidAuthorization")
