"""Check the readiness harness with inert in-memory observations."""

from dataclasses import replace
import json
from pathlib import Path
import unittest

from foundry_readiness import (
    MissingReceiptTrace, ReadinessMismatch, ReadinessTrace, ReceiptPreparation, WorkWindow,
    timing_report, validate_missing_receipt, validate_traces,
)
from run_token_foundry import run_fixture, run_readiness_check, run_receipt_bootstrap_check
from shared.token_foundry import Adapter, AdapterPin, Operation, Phase


OUTPOINT = f"{'12' * 32}:0"


def inert_traces():
    cold = ReadinessTrace(
        source="inert", input_outpoint=OUTPOINT, prepared_outpoint=OUTPOINT, spent_outpoint=OUTPOINT,
        payment_id="payment-intent", received_receipt_id="existing-receipt", used_receipt_id="existing-receipt",
        prior_receipt_regenerations=0, received_ns=10, preparation_trigger="send", preparation=WorkWindow(35, 67),
        send_requested_ns=30, payment_fixed_ns=40, send_ready_ns=90, settlement_proof=WorkWindow(68, 90),
        wallet_provenance=WorkWindow(62, 115),
    )
    hot = replace(cold, preparation_trigger="receive", preparation=WorkWindow(11, 27),
                  send_ready_ns=57, settlement_proof=WorkWindow(28, 57), wallet_provenance=WorkWindow(45, 80))
    return {"cold": cold, "hot": hot}


class ReadinessTests(unittest.TestCase):
    def test_receive_starts_hot_preparation_and_reuses_receipt(self):
        traces = inert_traces()
        validate_traces(traces)
        cold, hot = map(timing_report, (traces["cold"], traces["hot"]))
        self.assertEqual(cold["preparation"]["wall_after_payment_ns"], 27)
        self.assertEqual(hot["preparation"]["wall_after_payment_ns"], 0)
        self.assertEqual(hot["payment_to_send_ready_ns"], 17)
        self.assertEqual(hot["settlement_proof"]["wall_after_payment_ns"], 17)
        self.assertEqual(hot["wallet_provenance"]["wall_after_payment_ns"], 35)
        self.assertGreater(hot["wallet_provenance"]["ready_ns"], hot["send_ready_ns"])

    def test_readiness_must_precede_send_request_and_use_the_received_output(self):
        for change, message in (
            ({"preparation": WorkWindow(11, 31)}, "ready before send"),
            ({"preparation_trigger": "send"}, "receive must trigger"),
            ({"spent_outpoint": "unrelated:0"}, "exact received outpoint"),
            ({"payment_id": "different payment"}, "same input, payment"),
            ({"used_receipt_id": "another-receipt"}, "reuse the received receipt"),
            ({"prior_receipt_regenerations": 1}, "without regenerating"),
            ({"settlement_proof": WorkWindow(42, 58)}, "settlement proof is required"),
            ({"wallet_provenance": WorkWindow(11, 28)}, "bind the fixed payment"),
            ({"settlement_proof": None}, "same proof tracks"),
        ):
            with self.subTest(change=change):
                traces = inert_traces()
                traces["hot"] = replace(traces["hot"], **change)
                with self.assertRaisesRegex(ReadinessMismatch, message):
                    validate_traces(traces)
        traces = inert_traces()
        traces["cold"] = replace(traces["cold"], preparation=WorkWindow(12, 32))
        with self.assertRaisesRegex(ReadinessMismatch, "cold: defer preparation"):
            validate_traces(traces)

    def test_missing_providers_and_exact_fixture_edge(self):
        fixture = json.loads(Path(__file__).with_name("token_foundry_lifecycle.json").read_text(encoding="utf-8"))
        report = run_fixture(fixture, {"spv-token": None, "coloroot": None})
        check, = report["readiness_checks"]
        self.assertEqual((check["receive"], check["send"]), ("cold-receive", "onward"))
        self.assertEqual(check["adapters"], {
            "spv-token": {"status": "adapter_not_provided"},
            "coloroot": {"status": "adapter_not_provided"},
        })
        fixture["readiness_checks"][0]["send"] = "split"
        with self.assertRaisesRegex(ValueError, "exact received output"):
            run_fixture(fixture, {"spv-token": None, "coloroot": None})

    def test_inert_traces_cannot_count_as_adapter_evidence(self):
        pin = AdapterPin("inert", "a1" * 32, "b2" * 32)
        adapter = Adapter(pin, pin, {
            (Operation.RECEIVE, Phase.VALIDATE): lambda _: None,
            (Operation.TRANSFER, Phase.PREPARE): lambda _: None,
        })
        receive, send = {"operation": "receive"}, {"operation": "transfer"}
        result = run_readiness_check(receive, send, lambda *_: (adapter, inert_traces()))
        self.assertEqual(result["status"], "infrastructure_error")
        self.assertNotIn("timings", result)
        absent = Adapter(pin, pin, {})
        result = run_readiness_check(receive, send, lambda *_: (absent, inert_traces()))
        self.assertEqual(result["status"], "unsupported_capability")



class MissingReceiptTests(unittest.TestCase):
    def setUp(self):
        self.preparation = ReceiptPreparation(OUTPOINT, "receive", 11, 14, ())
        self.trace = MissingReceiptTrace("inert", OUTPOINT, None, 10, 12, 25, (self.preparation,))

    def test_receive_starts_once_for_the_current_output(self):
        self.assertEqual(validate_missing_receipt(self.trace), self.preparation)

    def test_rejects_receipt_reuse_in_bootstrap_and_missing_or_duplicate_starts(self):
        for change, error in (
            ({"reusable_receipt_id": "original"}, "without a reusable receipt"),
            ({"preparations": ()}, "exactly one preparation"),
            ({"preparations": (self.preparation, self.preparation)}, "exactly one preparation"),
        ):
            with self.subTest(change=change), self.assertRaisesRegex(ReadinessMismatch, error):
                validate_missing_receipt(replace(self.trace, **change))

    def test_rejects_wrong_output_future_material_and_late_start(self):
        for change, error in (
            ({"outpoint": "different:0"}, "exact received outpoint"),
            ({"payment_bound_material": ("candidate_transaction",)}, "next-payment material"),
            ({"trigger": "send"}, "receive must queue"),
            ({"queued_ns": 13}, "receive must queue"),
            ({"started_ns": self.trace.send_requested_ns}, "before send is requested"),
        ):
            with self.subTest(change=change), self.assertRaisesRegex(ReadinessMismatch, error):
                validate_missing_receipt(replace(self.trace, preparations=(replace(self.preparation, **change),)))

    def test_bootstrap_row_keeps_missing_adapters_and_withholds_send_material(self):
        fixture = json.loads(Path(__file__).with_name("token_foundry_lifecycle.json").read_text(encoding="utf-8"))
        providers = {"spv-token": None, "coloroot": None}
        row, = run_fixture(fixture, providers)["receipt_bootstrap_checks"]
        self.assertEqual((row["receive"], row["send"]), ("cold-receive", "onward"))
        self.assertEqual(row["adapters"], {
            "spv-token": {"status": "adapter_not_provided"},
            "coloroot": {"status": "adapter_not_provided"},
        })
        pin = AdapterPin("inert", "a1" * 32, "b2" * 32)
        adapter = Adapter(pin, pin, {(Operation.RECEIVE, Phase.VALIDATE): lambda _: None})
        seen = []

        def provider(receive):
            seen.append(receive)
            return adapter, self.trace

        receive = {"operation": "receive", "receipt_for": "merge:payment"}
        send = {"operation": "transfer", "inputs": ["merge:payment"], "outputs": {"payment": 60}}
        result = run_receipt_bootstrap_check(receive, send, provider)
        self.assertEqual(seen, [receive])
        self.assertEqual(result["status"], "infrastructure_error")
        self.assertIn("measured trace", result["detail"])
        self.assertNotIn("timings", result)


if __name__ == "__main__":
    unittest.main()
