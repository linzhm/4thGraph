"""Run a real project reactor through Foundry on the current platform host."""

from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.workflow.project_contract import ABI, ContractError
from shared.sdk.examples.pels_counter import load_counter
from shared.token_foundry import Adapter, AdapterPin, PROJECT_ABI, UnsupportedCapability
from tools.build_project_contract import build


class FoundryHostIdentityTests(TestCase):
    def test_host_abi_is_current_and_legacy_pin_is_not_a_current_approval(self):
        self.assertEqual(PROJECT_ABI, ABI)
        legacy = AdapterPin("pels-counter", "11" * 32, "22" * 32,
                            project_abi="4thgraph.project-contract/1")
        with self.assertRaisesRegex(ValueError, "locally approved artifact"):
            Adapter(legacy, legacy, {})


@skipUnless(shutil.which("go") and shutil.which("node"), "requires Go and Node WASI")
class FoundryProjectHostTests(TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = TemporaryDirectory()
        cls.addClassCleanup(scratch.cleanup)
        output = Path(scratch.name) / "counter"
        artifact = build("pels-counter", output)
        cls.manifest = output / artifact["file"]
        module = json.loads(cls.manifest.read_bytes())["module"]
        # The caller, outside the adapter loader, selects the freshly built release.
        module_digest = sha256((output / module["file"]).read_bytes()).hexdigest()
        cls.pin = AdapterPin("pels-counter", artifact["sha256"], module_digest)

    def test_real_counter_recognition_preparation_and_witness(self):
        host, adapter = load_counter(self.manifest, self.pin)
        self.assertEqual(adapter.transaction_methods, ("transfer",))
        parent = Transaction((Input(bytes(32), 0),), (Output(3000, host.template),))
        result = adapter.dispatch("recognize", "validate", {"parent": parent, "vout": 0})
        self.assertEqual((result.status, result.pin), ("Match", self.pin))
        self.assertEqual(result.original["parameters"], "0000000000")
        successor = host.template[:1] + bytes.fromhex("0100000000") + host.template[6:]
        candidate = Transaction((Input(parent.txid_wire(), 0),), (Output(2000, successor),))
        req = {"parent": parent, "candidate": candidate}
        prepared = adapter.dispatch("transfer", "prepare", req)
        self.assertEqual(prepared, host.prepare(parent, candidate, 0, "advance"))
        self.assertEqual(prepared["candidate"], sha256(candidate.serialize()).hexdigest())
        self.assertEqual(prepared["outpoint"], candidate.inputs[0].outpoint().hex())
        self.assertEqual(prepared["mode"], 0x41)
        built = adapter.dispatch("transfer", "assemble", {**req, "prepared": prepared})
        self.assertEqual(built, {"status": "Built",
                                 "script_sig": push(bytes.fromhex(prepared["preimage"])).hex()})

        changed = replace(candidate, locktime=1)
        with self.assertRaises(ContractError) as error:
            adapter.dispatch("transfer", "assemble", {**req, "candidate": changed, "prepared": prepared})
        self.assertEqual(error.exception.status, "CandidateMismatch")
        with self.assertRaises(UnsupportedCapability):
            adapter.dispatch("issue", "prepare", {})

    def test_wrong_manifest_or_module_is_rejected(self):
        with self.assertRaises(ContractError) as error:
            load_counter(self.manifest, replace(self.pin, profile_sha256="00" * 32))
        self.assertEqual(error.exception.status, "UnapprovedManifest")
        with self.assertRaisesRegex(ValueError, "locally approved artifact"):
            load_counter(self.manifest, replace(self.pin, artifact_sha256="00" * 32))
