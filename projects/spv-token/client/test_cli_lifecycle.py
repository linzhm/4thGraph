"""Use the actual historical signed bytes to exercise the public operator CLI."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from archive_operations import ArchiveOperations
from lifecycle import Prepared
from spv_token_cli import verify


PROJECT = Path(__file__).resolve().parents[1]
FIXTURE = PROJECT / "fixtures/two-slot-lifecycle-regtest"


class LifecycleCliTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.operations = ArchiveOperations(FIXTURE)
        cls.policy = cls.operations.policy
        cls.archive = cls.operations.archive

    def test_archive_rebuilds_all_actions(self):
        for name in self.archive["actions"]:
            with self.subTest(name=name):
                action, request, approvals, context, proof, expected = self.operations.request(name)
                plan = Prepared.build(self.policy, action, request)
                self.assertEqual(plan.proving_request()["statement"], proof["statement"])
                transaction = plan.assemble(self.policy, approvals, proof, proof["public_signals"], context)
                self.assertEqual(transaction.serialize(), expected.serialize())

    def test_public_cli_prepares_and_assembles(self):
        action, request, approvals, context, proof, expected = self.operations.request("freeze-carol")
        with tempfile.TemporaryDirectory() as directory:
            paths = {}
            for key, value in (("policy", self.policy), ("intent", request), ("signatures", approvals),
                               ("context", context), ("proof", proof)):
                path = Path(directory) / (key + ".json")
                path.write_text(json.dumps(value))
                paths[key] = str(path)
            cli = [sys.executable, str(PROJECT / "spv-token")]
            prepared = subprocess.run(cli + ["prepare", action, "--policy", paths["policy"],
                                            "--intent", paths["intent"]], cwd=directory, check=True, capture_output=True)
            self.assertEqual(json.loads(prepared.stdout)["proving"]["statement"], proof["statement"])
            assembled = subprocess.run(cli + ["assemble", action, *[
                part for key, value in paths.items() for part in ("--" + key, value)]],
                cwd=directory, check=True, capture_output=True)
            self.assertEqual(json.loads(assembled.stdout)["signed_transaction"], expected.serialize().hex())

    def test_rejects_other_proof_statement_and_bad_policy_pin(self):
        action, request, approves, context, proof, _ = self.operations.request("unfreeze-carol")
        plan = Prepared.build(self.policy, action, request)
        with self.assertRaisesRegex(ValueError, "public signals"):
            plan.assemble(self.policy, approves, proof, ["1", "2"], context)
        config = dict(self.policy, verifier_lock_sha256="0" * 64)
        with self.assertRaisesRegex(ValueError, "pinned Script"):
            Prepared.build(config, action, request)

    def test_receipt_binds_the_exact_output(self):
        row = self.archive["actions"]["alice-to-bob"]
        _, request, _, _, _, tx = self.operations.request("alice-to-bob")
        headers = {"network": "regtest", "headers": self.archive["headers"][:row["tip"] + 1]}
        packet = {"network": "regtest", "payment": row["payment"], "parents": row["parents"]}
        expected = {"outpoint": tx.txid() + ":0", "coin": request["outputs"][0]}
        self.assertEqual(verify(self.policy, expected, headers, packet)["current_spend"], "unknown")
        with self.assertRaisesRegex(ValueError, "outpoint"):
            verify(self.policy, dict(expected, outpoint=tx.txid() + ":1"), headers, packet)
