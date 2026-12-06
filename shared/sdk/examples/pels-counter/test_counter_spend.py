"""Consumer conformance tests for the external PELS Counter fixture."""

from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import unittest

from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input
from fourthgraph.workflow.project_contract import ContractError, ProjectContract
from shared.token_foundry import UnsupportedCapability

from counter_spend import advance_candidate, fixture_parent, load_counter


class CounterSpendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = Path("contract/manifest.json")
        cls.host, cls.adapter = load_counter(cls.manifest, os.environ["APPROVED_MANIFEST_SHA256"])
        cls.parent = fixture_parent(cls.host)
        cls.recognized, cls.candidate = advance_candidate(cls.host, cls.parent)
        cls.request = {"parent": cls.parent, "candidate": cls.candidate}

    def test_approved_package_builds_script_sig_for_the_same_candidate(self):
        self.assertEqual(self.recognized["status"], "Match")
        self.assertEqual(self.adapter.pin.project_abi, "4thgraph.project-contract")
        self.assertEqual(self.adapter.capabilities, (("transfer", "assemble"), ("transfer", "prepare")))
        prepared = self.adapter.dispatch("transfer", "prepare", self.request)
        self.assertEqual(prepared["candidate"], sha256(self.candidate.serialize()).hexdigest())
        self.assertEqual(prepared["outpoint"], self.candidate.inputs[0].outpoint().hex())
        self.assertEqual(prepared["mode"], 0x41)
        built = self.adapter.dispatch("transfer", "assemble", {**self.request, "prepared": prepared})
        self.assertEqual(built["status"], "Built")
        self.assertEqual(built["script_sig"], push(bytes.fromhex(prepared["preimage"])).hex())
        self.assertEqual(self.candidate.inputs[0].script, b"")

    def test_swapped_manifest_approval_is_rejected(self):
        with self.assertRaises(ContractError) as error:
            ProjectContract(self.manifest, approved_digest="00" * 32)
        self.assertEqual(error.exception.status, "UnapprovedManifest")

    def test_missing_context_and_missing_capability_are_distinct(self):
        missing_amount = self.host.call("recognize", {
            "prevout": {"outpoint": Input(self.parent.txid_wire(), 0).outpoint().hex(),
                        "lock": self.parent.outputs[0].script.hex()},
        })
        self.assertEqual(missing_amount["status"], "MissingContext")
        self.assertEqual(self.host.call("build_script_pubkey", {})["status"], "UnsupportedCapability")
        with self.assertRaises(UnsupportedCapability):
            self.adapter.dispatch("receive", "validate", {})
        self.assertFalse(self.adapter.can_prepare_received_output)

    def test_original_preparation_cannot_be_assembled_for_a_changed_candidate(self):
        prepared = self.adapter.dispatch("transfer", "prepare", self.request)
        changed = replace(self.candidate, locktime=1)
        with self.assertRaises(ContractError) as error:
            self.adapter.dispatch("transfer", "assemble", {**self.request, "candidate": changed, "prepared": prepared})
        self.assertEqual(error.exception.status, "CandidateMismatch")


if __name__ == "__main__":
    unittest.main()
