"""Exercise the real Foundry planner with Charter's inert wallet fixtures."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from foundry_preparation import managed_receipt_adapter
from shared.token_foundry import (
    AcceptedOutput, AdapterPin, MissingReceiptPrerequisite, PrepareReceipt, ReuseVerifiedReceipt,
)
from test_managed_receipt_preparation import (
    APPROVAL, CHANGE, DEPLOYMENT, GUEST_POLICY, INERT_PROOF, InertQueue, SOURCE, expect_change, received,
)
from wallet_store import import_coin, import_recursive_coin


class FoundryPreparationTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.wallet = Path(directory.name) / "wallet.sqlite"
        self.queue = InertQueue()
        self.predecessor = Mock(return_value=(INERT_PROOF, 2))
        self.pin = AdapterPin("spv-token", DEPLOYMENT["profile_sha256"], "ad" * 32)
        self.adapter, self.hook = self.bind(self.pin)
        self.tx = received()
        self.expect = expect_change(self.tx)
        self.verified = {**self.expect, "profile_sha256": self.pin.profile_sha256}
        self.output = AcceptedOutput(self.expect["outpoint"], sha256(CHANGE.serialize()).hexdigest(),
                                     self.pin.profile_sha256)

    def bind(self, loaded):
        return managed_receipt_adapter(self.pin, loaded, wallet=self.wallet, executor=self.queue, approval=APPROVAL,
                                       guest_policy=GUEST_POLICY, predecessor=self.predecessor)

    def accept(self):
        with patch("wallet_store.verify_lineage", return_value=self.verified):
            return import_coin(self.wallet, DEPLOYMENT, self.expect, [{"transaction_hex": self.tx.serialize().hex()}],
                               receipt_preparation=self.hook)

    def test_planner_reports_pending_then_exact_inputs_without_another_job(self):
        plan = self.adapter.prepare_received_output
        self.assertTrue(self.adapter.can_prepare_received_output)
        self.assertEqual(plan(self.output), MissingReceiptPrerequisite(
            self.output, (f"charter:accepted-output:{self.output.outpoint}",)))
        self.assertFalse(self.queue.jobs)

        self.accept()
        inputs = (f"charter:renew-lineage-inputs:{self.output.outpoint}",)
        self.assertEqual(plan(self.output), MissingReceiptPrerequisite(self.output, inputs))
        self.predecessor.assert_not_called()
        self.queue.run_next()
        future, _, target = self.queue.jobs[0]
        material = future.result()
        self.assertEqual(plan(self.output), PrepareReceipt(self.output, inputs))
        self.assertEqual(plan(self.output).input_refs, inputs)
        self.assertIs(self.hook.for_output(target).result(), material)
        self.assertEqual(material.transaction, self.tx.serialize())
        self.assertEqual(json.loads(material.expectation_json)["coin"]["outpoint"]["vout"], 1)
        self.predecessor.assert_called_once_with(f"{SOURCE.txid()}:0")
        self.assertEqual(len(self.queue.jobs), 1)

    def test_verified_portable_receipt_is_reused_only_for_the_exact_digest(self):
        verified = {**self.verified, "output_sha256": self.output.output_sha256}
        with patch("recursive_receipt.verify_recursive", return_value=verified):
            import_recursive_coin(self.wallet, DEPLOYMENT, self.expect, {"proof": "inert"},
                                  APPROVAL, Path("unused"), receipt_preparation=self.hook)
        plan = self.adapter.prepare_received_output
        self.assertEqual(plan(self.output),
                         ReuseVerifiedReceipt(self.output, f"charter:portable-receipt:{self.output.outpoint}"))
        other_output = AcceptedOutput(self.output.outpoint, "ee" * 32, self.output.profile_sha256)
        self.assertIsInstance(plan(other_output), MissingReceiptPrerequisite)
        self.assertFalse(self.queue.jobs)
        self.predecessor.assert_not_called()

    def test_missing_parent_is_reported_from_the_existing_job(self):
        self.predecessor.return_value = None
        self.accept()
        self.queue.run_next()
        plan = self.adapter.prepare_received_output
        self.assertEqual(plan(self.output), MissingReceiptPrerequisite(
            self.output, (f"charter:predecessor-receipt:{SOURCE.txid()}:0",)))
        self.predecessor.assert_called_once()
        self.assertEqual(len(self.queue.jobs), 1)

    def test_profile_and_loaded_artifact_mismatch_are_rejected(self):
        output = AcceptedOutput(self.output.outpoint, self.output.output_sha256, "fe" * 32)
        with self.assertRaisesRegex(ValueError, "different profile"):
            self.adapter.prepare_received_output(output)
        with self.assertRaisesRegex(ValueError, "locally approved artifact"):
            self.bind(AdapterPin("spv-token", self.pin.profile_sha256, "fe" * 32))
        self.assertFalse(self.queue.jobs)
