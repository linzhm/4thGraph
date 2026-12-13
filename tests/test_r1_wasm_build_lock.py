"""R1's optional ScriptPubKey builder reproduces the archived lock."""
from hashlib import new, sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.artifacts import script_listing
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.workflow.project_contract import ABI, ProjectContract


ROOT = Path(__file__).resolve().parents[1]
R1 = ROOT / "projects/p2pkh-r1/versions/v0.6.0/contract"
TEMPLATE = "p2pkh-r1@0.6.0"


class R1ScriptPubKeyBuilderTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("GO") and shutil.which("node"), "requires GO and node")
    def test_construct_recognize_and_replay_archived_spend(self):
        try:
            if chain_metadata()["commit"] != CONTEXT_PIN:
                self.skipTest("requires pinned chain-gang")
            from fourthgraph.bsv.chain_gang import validate_at_heights
        except ImportError:
            self.skipTest("requires pinned chain-gang")

        with TemporaryDirectory() as scratch:
            target = Path(scratch) / "contract"
            subprocess.run(
                [sys.executable, "tools/build_project_contract.py", "p2pkh-r1", str(target)],
                cwd=ROOT, check=True, capture_output=True, text=True,
            )
            manifest = target / "manifest.json"
            host = ProjectContract(manifest, sha256(manifest.read_bytes()).hexdigest())
            self.assertEqual(host.package["abi"], ABI)
            self.assertEqual(host.template, (R1 / "template.script").read_bytes())
            receipt = json.loads((R1 / "receipt.json").read_text())
            key = bytes.fromhex(receipt["public_key"])
            owner = new("ripemd160", sha256(key).digest()).hexdigest()
            lock = host.build_script_pubkey(TEMPLATE, {"owner_hash160": owner})
            other_lock = host.build_script_pubkey(TEMPLATE, {"owner_hash160": "00" * 20})
            self.assertNotEqual(lock, other_lock)

            row = receipt["steps"][0]
            parent = Transaction.parse(bytes.fromhex(row["parent_tx"]))
            signed = Transaction.parse(bytes.fromhex(row["raw_tx"]))
            self.assertEqual(lock, parent.outputs[0].script)
            self.assertEqual(host.recognize(parent, 0, key), {"status": "Match", "parameters": owner})
            other_parent = Transaction((Input(bytes(32), 0),), (Output(10000, other_lock),))
            self.assertEqual(host.recognize(other_parent, 0, key)["status"], "NotOwned")

            unsigned = signed.with_script(0, b"")
            signature = bytes.fromhex(list(script_listing(signed.inputs[0].script))[2]["data_hex"])
            script_sig = host.build_script_sig(parent, unsigned, 0, "ordinary-all", key, authorizations=(signature,))
            reconstructed = unsigned.with_script(0, script_sig)
            self.assertEqual(reconstructed.serialize().hex(), row["raw_tx"])
            validate_at_heights(
                reconstructed, (parent,), spend_height=receipt["spend_height"],
                activation_height=receipt["activation_height"],
                utxo_heights=(receipt["utxo_height"],),
            )
