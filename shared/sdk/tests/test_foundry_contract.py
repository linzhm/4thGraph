"""Check the standalone Foundry adapter with inert host data."""

from dataclasses import replace
from unittest import TestCase

from shared.token_foundry import (
    AcceptedOutput,
    Adapter,
    AdapterPin,
    MissingReceiptPrerequisite,
    Operation,
    Phase,
    PrepareReceipt,
    ReuseVerifiedReceipt,
    UnsupportedCapability,
)


PIN = AdapterPin("fixture", "11" * 32, "22" * 32)
OUTPUT = AcceptedOutput("33" * 32 + ":1", "44" * 32, PIN.profile_sha256)


class FoundryContractTests(TestCase):
    def test_transaction_methods_list_only_registered_actions_once(self):
        handlers = {
            (Operation.BUILD_LOCK, Phase.PREPARE): self.fail,
            (Operation.RECOGNIZE, Phase.VALIDATE): self.fail,
            (Operation.RECEIVE, Phase.VALIDATE): self.fail,
            (Operation.VERIFY, Phase.VALIDATE): self.fail,
        }
        self.assertEqual(Adapter(PIN, PIN, handlers).transaction_methods, ())
        handlers.update({
            (Operation.TRANSFER, Phase.PREPARE): self.fail,
            (Operation.TRANSFER, Phase.ASSEMBLE): self.fail,
            (Operation.ISSUE, Phase.PREPARE): self.fail,
            (Operation.FREEZE, Phase.PREPARE): self.fail,
            (Operation.UNFREEZE, Phase.PREPARE): self.fail,
            (Operation.SEIZE, Phase.PREPARE): self.fail,
            (Operation.BURN, Phase.ASSEMBLE): self.fail,
        })
        adapter = Adapter(PIN, PIN, handlers)
        self.assertEqual(adapter.transaction_methods,
                         ("burn", "freeze", "issue", "seize", "transfer", "unfreeze"))
        self.assertTrue(all(type(method) is str for method in adapter.transaction_methods))
        with self.assertRaises(AttributeError):
            adapter.transaction_methods = ()
        with self.assertRaises(UnsupportedCapability):
            adapter.dispatch("burn", "prepare", {})

    def test_template_response_and_capability_use_the_approved_identity(self):
        response = {"status": "Match", "state": "fixture"}
        key = (Operation.RECOGNIZE, Phase.VALIDATE)
        adapter = Adapter(PIN, PIN, {key: lambda _: response})

        result = adapter.dispatch(*key, {})
        self.assertEqual((adapter.capabilities, result.pin, result.operation, result.status),
                         ((key,), PIN, Operation.RECOGNIZE, "Match"))
        self.assertEqual(dict(result.original), response)
        response["status"] = "changed"
        self.assertEqual(result.original["status"], "Match")
        with self.assertRaises(UnsupportedCapability):
            adapter.dispatch("build_lock", "prepare", {})

    def test_host_approval_binds_the_loaded_artifact(self):
        with self.assertRaisesRegex(ValueError, "locally approved artifact"):
            Adapter(PIN, replace(PIN, artifact_sha256="55" * 32), {})

    def test_received_output_plans_preserve_local_references(self):
        for plan in (ReuseVerifiedReceipt(OUTPUT, "local:receipt"),
                     PrepareReceipt(OUTPUT, ("local:parent",)),
                     MissingReceiptPrerequisite(OUTPUT, ("local:parent",))):
            with self.subTest(plan=plan):
                adapter = Adapter(PIN, PIN, {}, receipt_planner=lambda _: plan)
                self.assertTrue(adapter.can_prepare_received_output)
                self.assertEqual(adapter.prepare_received_output(OUTPUT), plan)

    def test_received_output_rejects_missing_or_mismatched_planning(self):
        with self.assertRaises(UnsupportedCapability):
            Adapter(PIN, PIN, {}).prepare_received_output(OUTPUT)
        other = replace(OUTPUT, outpoint="33" * 32 + ":2")
        adapter = Adapter(PIN, PIN, {}, receipt_planner=lambda _: PrepareReceipt(other, ("local:parent",)))
        with self.assertRaisesRegex(ValueError, "different output"):
            adapter.prepare_received_output(OUTPUT)
        with self.assertRaisesRegex(ValueError, "different profile"):
            adapter.prepare_received_output(replace(OUTPUT, profile_sha256="55" * 32))
        adapter = Adapter(PIN, PIN, {}, receipt_planner=lambda out: PrepareReceipt(out, ()))
        with self.assertRaisesRegex(ValueError, "explicit local references"):
            adapter.prepare_received_output(OUTPUT)
