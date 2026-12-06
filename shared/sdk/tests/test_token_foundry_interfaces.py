"""Exercise the interface report with the published Charter probe."""

import json
from pathlib import Path
from dataclasses import replace
import unittest

from foundry_interfaces import run_interface_fixture
from run_token_foundry import spv_provider
from shared.token_foundry import Adapter, AdapterPin, Operation, Phase, TemplateResult, UnsupportedCapability


class InterfaceTests(unittest.TestCase):
    def setUp(self):
        self.fixture = json.loads(Path(__file__).with_name("token_foundry_lifecycle.json").read_text(encoding="utf-8"))

    def test_available_native_result_and_reported_coloroot_support_are_separate(self):
        report = run_interface_fixture(self.fixture, spv_provider)
        charter, coloroot = (report["adapters"][name] for name in ("charter", "coloroot"))
        self.assertEqual(report["shared_verified"], [])
        self.assertFalse(report["parity_passed"])
        self.assertEqual(report["script_verification"], "not_run")
        self.assertEqual(report["required_shared"], ["build_lock/prepare", "recognize/validate"])
        self.assertEqual((charter["status"], charter["backend"]), ("loaded", "native"))
        prepare = charter["capabilities"]["transfer/prepare"]
        self.assertEqual(prepare["status"], "passed")
        self.assertEqual(prepare["result"]["signing"]["action"], "transfer")
        self.assertEqual(charter["capabilities"]["build_lock/prepare"]["status"], "unsupported_capability")
        self.assertEqual(coloroot["status"], "adapter_not_provided")
        self.assertEqual(coloroot["capabilities"]["recognize/validate"], {
            "status": "supported_not_exercised", "source": "published_handoff",
        })
        self.assertEqual(coloroot["capabilities"]["transfer/prepare"]["status"], "unsupported_capability")
        self.assertNotIn("artifact_sha256", coloroot)
        self.assertNotIn("result", coloroot["capabilities"]["recognize/validate"])

    def test_unreadable_supplied_bundle_cannot_reach_a_protocol_fallback(self):
        report = run_interface_fixture(self.fixture, spv_provider,
                                       coloroot_manifest=Path("/nonexistent-cr03-bundle/manifest.json"))
        self.assertEqual(report["adapters"]["coloroot"]["status"], "infrastructure_error")
        self.assertEqual(report["shared_verified"], [])

    def test_report_uses_independent_charter_pin_and_expected_result(self):
        def wrong_pin(stage):
            adapter, request, expected = spv_provider(stage)
            adapter.pin = replace(adapter.pin, protocol="coloroot")
            return adapter, request, expected

        with self.assertRaisesRegex(ValueError, "approved native fixture"):
            run_interface_fixture(self.fixture, wrong_pin)

        def wrong_expected(stage):
            adapter, request, _ = spv_provider(stage)
            return adapter, request, {"signing": {}}

        report = run_interface_fixture(self.fixture, wrong_expected)
        self.assertEqual(report["adapters"]["charter"]["capabilities"]["transfer/prepare"]["status"], "passed")

    def test_template_recognition_is_not_receipt_evidence(self):
        pin = AdapterPin("inert", "ab" * 32, "cd" * 32)
        adapter = Adapter(pin, pin, {(Operation.RECOGNIZE, Phase.VALIDATE): lambda _: {"status": "NoMatch"}})
        result = adapter.dispatch("recognize", "validate", {})
        self.assertIsInstance(result, TemplateResult)
        self.assertEqual((result.operation, result.pin, result.status), (Operation.RECOGNIZE, pin, "NoMatch"))
        self.assertEqual(dict(result.original), {"status": "NoMatch"})
        with self.assertRaises(UnsupportedCapability):
            adapter.dispatch("receive", "validate", {})
        with self.assertRaises(ValueError):
            Adapter(pin, pin, {(Operation.BUILD_LOCK, Phase.ASSEMBLE): lambda _: {}})
