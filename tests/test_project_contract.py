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

from fourthgraph.bsv.artifacts import describe_script
from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import without_codeseparators
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.workflow.preimage_constructor import build as compile_constructor
from fourthgraph.workflow.project_contract import ContractError, ProjectContract
from tools.build_project_contract import build
from tools.verify_project_contract import verify_bundle


ROOT=Path(__file__).resolve().parents[1]
COUNTER=ROOT/"projects/pels-counter/versions/v0.1.0/contract"
OWNER=ROOT/"projects/p2pkh-r1/versions/v0.6.0/contract"


def approved(directory):
    manifest=directory/"manifest.json"
    return ProjectContract(manifest,sha256(manifest.read_bytes()).hexdigest())


class ProjectContractTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("GO") and shutil.which("node"), "requires GO and the WASI runtime")
    def test_settlement_bundle_replays_both_paths(self):
        with TemporaryDirectory() as scratch:
            output = Path(scratch) / "settlement"
            subprocess.run([sys.executable, "tools/build_project_contract.py", "workflow-examples",
                            str(output), "--verify"], cwd=ROOT, check=True, capture_output=True)
            host = approved(output)
            saved = json.loads((output/"receipt.json").read_text())
            self.assertEqual([step["path"] for step in saved["steps"]], ["bip143", "otda"])
            self.assertEqual([step["unlock_bytes"] for step in saved["steps"]], [57, 49])
            for step in saved["steps"]:
                parent = Transaction.parse(bytes.fromhex(step["parent_tx"]))
                tx = Transaction.parse(bytes.fromhex(step["raw_tx"])).with_script(0, b"")
                path = step["path"]
                prepared = host.prepare(parent, tx, 0, path)
                rule = host.package["paths"][path]
                code = parent.outputs[tx.inputs[0].vout].script[rule["script_code_offset"]:]
                if path == "otda":
                    code = without_codeseparators(code)
                request = {"parent_hex": parent.serialize().hex(), "transaction_hex": tx.serialize().hex(),
                           "input_index": 0, "sighash": rule["mode"], "script_code_hex": code.hex(),
                           "chronicle_active": path == "otda", "prepared": prepared}
                planned = compile_constructor(request)
                self.assertEqual(planned["signing_digest_sha256d"], prepared["digest"])
                self.assertEqual(evaluate(bytes.fromhex(planned["program_hex"])),
                                 ([bytes.fromhex(prepared["preimage"])], []))
                with self.assertRaisesRegex(ValueError, "WASM prepared result differs"):
                    compile_constructor(dict(request, prepared=dict(prepared, digest="00" * 32)))
            self.assertIn("otda.before_activation", {case["id"] for case in saved["cases"]})
            for error in (RuntimeError("engine unavailable"), ValueError("unexpected validation error")):
                with self.subTest(error=error):
                    with patch("fourthgraph.bsv.chain_gang.validate_at_heights", side_effect=error):
                        with self.assertRaisesRegex(type(error), str(error)):
                            verify_bundle(output / "manifest.json", host.digest)
            receipt = output / "replay.json"
            cmd = [sys.executable, "tools/verify_project_contract.py", str(output/"manifest.json"),
                   "--approved-sha256", host.digest, "--output", str(receipt), "--replay"]
            subprocess.run(cmd + [str(output/"receipt.json")], cwd=ROOT, check=True, capture_output=True)
            self.assertTrue(all(step["engines"]["chain_gang"] for step in json.loads(receipt.read_text())["steps"]))
            saved["steps"][0]["raw_tx"] = saved["steps"][1]["raw_tx"]
            bad = output / "wrong-path.json"
            bad.write_text(json.dumps(saved))
            self.assertEqual(subprocess.run(cmd + [str(bad)], cwd=ROOT, capture_output=True).returncode, 1)

    def test_push_payload_is_not_a_signature_anchor(self):
        self.assertEqual(describe_script(bytes.fromhex("02abacabac"))["anchors"],
                         [{"offset":3,"op":"OP_CODESEPARATOR","bytes":1},{"offset":4,"op":"OP_CHECKSIG","bytes":1}])

    def test_verified_packages_record_outpoints_and_public_engine_evidence(self):
        for directory, count in ((OWNER,1),(COUNTER,2)):
            receipt=json.loads((directory/"receipt.json").read_text())
            self.assertEqual(receipt["manifest_sha256"],sha256((directory/"manifest.json").read_bytes()).hexdigest())
            self.assertEqual(len(receipt["steps"]),count)
            previous=None
            for row in receipt["steps"]:
                parent=Transaction.parse(bytes.fromhex(row["parent_tx"]))
                signed=Transaction.parse(bytes.fromhex(row["raw_tx"]))
                self.assertEqual(signed.txid(),row["txid"])
                self.assertEqual(signed.inputs[0].txid,parent.txid_wire())
                if previous:
                    self.assertEqual(parent,previous)
                previous=signed
            self.assertTrue(all(row["passed"] for row in receipt["cases"]))
            self.assertTrue(any(r["engines"]=={"bsv_node":True,"chain_gang":True} for r in receipt["cases"]))

    def test_archived_manifests_use_an_unsupported_abi(self):
        for directory in (OWNER, COUNTER):
            with self.subTest(directory=directory), self.assertRaises(ContractError) as error:
                approved(directory)
            self.assertEqual(error.exception.status, "UnsupportedABI")

    @unittest.skipUnless(os.environ.get("GO") and shutil.which("node"), "requires GO and the WASI runtime")
    def test_module_rename_and_parent_binding(self):
        with TemporaryDirectory() as temp:
            root=Path(temp)/"counter"
            build("pels-counter", root)
            digest=approved(root).digest
            m=root/"manifest.json"
            data=json.loads(m.read_text())
            (root/data["module"]["file"]).rename(root/"project-wallet.wasm")
            data["module"]["file"]="project-wallet.wasm"
            m.write_text(json.dumps(data))
            with self.assertRaisesRegex(ContractError,"local approval"):
                ProjectContract(m,digest)
            host=approved(root)
            parent=Transaction((Input(bytes(32),0),),(Output(10_000,host.template),))
            self.assertEqual(host.recognize(parent,0)["status"],"Match")
            tx=Transaction((Input(bytes(32),0),),(Output(9000,host.template),))
            with self.assertRaisesRegex(ContractError,"actual parent"):
                host.prepare(parent,tx,0,"advance")
            (root/"project-wallet.wasm").write_bytes(b"invalid")
            with self.assertRaisesRegex(ContractError,"digest mismatch"):
                approved(root)

    def test_regtest_and_smoke_are_separate_levels(self):
        owner=json.loads((OWNER/"manifest.json").read_text())
        self.assertEqual(owner["paths"]["ordinary-all"]["mode"],65)
        cases=json.loads((OWNER/"cases.json").read_text())
        self.assertTrue(any(c["expect"]=={"status":"NotOwned","signer_calls":0} for c in cases["cases"]))
