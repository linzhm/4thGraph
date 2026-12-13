"""Observe committed Charter receipt work through the real host SDK."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from foundry_preparation import managed_receipt_adapter
from proof_lineage import POLICY_SCHEMA
from receipt_preparation import ReceiptPreparation
from recursive_receipt import digest
from shared.token_foundry import AcceptedOutput, AdapterPin, MissingReceiptPrerequisite, PrepareReceipt, ReuseVerifiedReceipt
from test_receipt_preparation import APPROVAL, APPROVAL_ID, EXPECT, InertQueue, OUTPOINT, POLICY, PORTABLE, REQUEST, VERIFIED
from wallet_store import import_coin, import_recursive_coin


PROFILE = {"approval": "test-only", "asset_id": "11" * 32}
MANAGED_POLICY = {**POLICY, "schema": POLICY_SCHEMA, "profile": PROFILE, "profile_sha256": digest(PROFILE)}
PIN = AdapterPin("spv-token", digest(PROFILE), "44" * 32)
TARGET = AcceptedOutput(OUTPOINT, PORTABLE["output_sha256"], PIN.profile_sha256)
INPUTS = (f"fixture:stored-input:{OUTPOINT}",)


class FoundryPreparationTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.wallet = Path(directory.name) / "wallet.sqlite"
        self.queue = InertQueue()
        self.preparation = ReceiptPreparation(self.queue, lambda target: INPUTS, approval_sha256=APPROVAL_ID,
                                              deployment_sha256=digest(MANAGED_POLICY))
        self.adapter = managed_receipt_adapter(PIN, PIN, wallet=self.wallet, policy=MANAGED_POLICY,
                                               preparation=self.preparation)

    def admit_native(self):
        result = {**VERIFIED, "profile_sha256": PIN.profile_sha256}
        with patch("wallet_store.verify_lineage", return_value=result):
            import_coin(self.wallet, MANAGED_POLICY, EXPECT, [REQUEST], receipt_preparation=self.preparation)

    def test_sdk_observes_absent_pending_and_prepared_without_scheduling(self):
        query = self.adapter.prepare_received_output
        self.assertTrue(self.adapter.can_prepare_received_output)
        self.assertEqual(query(TARGET), MissingReceiptPrerequisite(TARGET, (f"charter:accepted-output:{OUTPOINT}",)))
        self.assertEqual(self.queue.jobs, [])
        self.admit_native()
        self.assertEqual(query(TARGET), MissingReceiptPrerequisite(TARGET, (f"charter:receipt-inputs:{OUTPOINT}",)))
        self.queue.finish()
        self.assertEqual(query(TARGET), PrepareReceipt(TARGET, INPUTS))
        self.assertEqual(query(TARGET), PrepareReceipt(TARGET, INPUTS))
        self.assertEqual(len(self.queue.jobs), 1)

    def test_same_output_with_wrong_digest_has_no_preparation(self):
        self.admit_native()
        self.queue.finish()
        other = AcceptedOutput(OUTPOINT, "22" * 32, PIN.profile_sha256)
        self.assertIsInstance(self.adapter.prepare_received_output(other), MissingReceiptPrerequisite)
        self.assertEqual(len(self.queue.jobs), 1)

    def test_portable_receipt_yields_reuse_without_scheduling(self):
        with patch("recursive_receipt.verify_recursive", return_value=PORTABLE):
            import_recursive_coin(self.wallet, MANAGED_POLICY, EXPECT, {"proof": "inert"}, APPROVAL, Path("unused"),
                                  receipt_preparation=self.preparation)
        self.assertEqual(self.adapter.prepare_received_output(TARGET),
                         ReuseVerifiedReceipt(TARGET, f"charter:portable-receipt:{OUTPOINT}"))
        self.assertEqual(self.queue.jobs, [])

    def test_executor_errors_remain_visible_to_the_caller(self):
        self.admit_native()
        self.queue.jobs[0][0].set_exception(RuntimeError("worker failed"))
        with self.assertRaisesRegex(RuntimeError, "worker failed"):
            self.adapter.prepare_received_output(TARGET)

    def test_adapter_rejects_wrong_deployment_or_profile(self):
        with self.assertRaisesRegex(ValueError, "configured for a different deployment"):
            managed_receipt_adapter(PIN, PIN, wallet=self.wallet, policy={**MANAGED_POLICY, "other": True},
                                    preparation=self.preparation)
        wrong = AdapterPin("spv-token", "22" * 32, PIN.artifact_sha256)
        with self.assertRaisesRegex(ValueError, "uses a different profile"):
            managed_receipt_adapter(wrong, wrong, wallet=self.wallet, policy=MANAGED_POLICY,
                                    preparation=self.preparation)
