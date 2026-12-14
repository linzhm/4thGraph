"""Run the isolated Path CLI and hand the fifth output to direct OPEN."""
from dataclasses import replace
import json
import subprocess
import sys
import unittest

from offline_path_cli import PROJECT, compile_profile, free_output, compile_path, load_deploy, tx, vm
from offline_five import verify_input, path_witness
from namespace_project.direct_fixed_delivery import prepare_open


class PathCLI(unittest.TestCase):
    def invoke(self, *args, data=b"", error=None):
        result = subprocess.run([sys.executable, PROJECT / "reference/offline_registration.py", *args],
                                input=data, capture_output=True, timeout=60)
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr.decode())
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

    def test_path(self):
        root = self.invoke("path-init")
        history = self.invoke("path-expand", "money.yes", data=root)
        self.assertEqual(self.invoke("path-expand", "money.yes", data=history), history)
        rows = [tx.Transaction.parse(bytes.fromhex(line.decode())) for line in history.splitlines()]
        self.assertEqual(len(rows), 6)
        policy = compile_profile(load_deploy(PROJECT / "contract/direct-fixed/cases.auction-five-v4.json"))
        path = compile_path(free_output(policy), five=True)
        sponsor = tx.Transaction((tx.Input(b"S"*32, 1),), (tx.Output(72201, b"\x51"),))

        def opening(t):
            return prepare_open(policy, t.serialize(), 0, sponsor.serialize(), 0, bidder=b"B"*20,
                                zone=b"Z"*32, gate_height=110, min_fee_sats=5000, max_fee_sats=5000,
                                opening_sats=67201)

        for i, char in enumerate("money", 1):
            view = json.loads(self.invoke("path-query", "money"[:i]+".yes", data=history))
            self.assertTrue(view["control"])
            if i == 5:
                self.assertEqual(view["created_free"], [rows[i].txid(), 0])
                opening(rows[i])
                continue
            self.assertIsNone(view["created_free"])
            with self.assertRaisesRegex(ValueError, "actual Free output"):
                opening(rows[i])
            parent = rows[i-1]
            index = rows[i].inputs[0].vout
            bad = replace(rows[i], outputs=(path.free_output, *rows[i].outputs))
            proof = path_witness(path, parent, index, bad, char)
            with self.assertRaisesRegex(vm.ScriptError, "EQUALVERIFY"):
                verify_input(bad, parent.outputs[index], path.code, proof)
        branch = self.invoke("path-expand", "monex.yes", data=history)
        self.assertEqual(len(branch.splitlines()), 7)
        self.assertEqual(json.loads(self.invoke("path-query", "money.yes", data=branch)), view)
        self.invoke("path-query", "money.yes", data=history[len(root):], error="pinned root")
        self.invoke("path-query", "money.yes", data=history+history.splitlines()[-1]+b"\n", error="unavailable")
        self.invoke("path-expand", "money-.yes", data=root, error="canonical")


if __name__ == "__main__":
    unittest.main()
