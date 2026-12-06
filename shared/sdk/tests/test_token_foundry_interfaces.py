"""Exercise the interface report with the published Charter probe."""

from contextlib import redirect_stdout
from dataclasses import replace
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from foundry_interfaces import COLOROOT_ISSUANCE_BYTES, read_coloroot_case, run_interface_fixture
from run_token_foundry import main, spv_provider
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

    def test_missing_supplied_manifest_keeps_adapter_unavailable(self):
        with TemporaryDirectory() as directory:
            archive = Path(directory)
            report = run_interface_fixture(self.fixture, None, charter_archive=archive,
                                           coloroot_manifest=archive / "manifest.json")
        self.assertEqual(report["adapters"]["coloroot"]["status"], "adapter_not_provided")
        self.assertEqual(report["shared_verified"], [])
        self.assertFalse(report["parity_passed"])

    def test_rebuilt_coloroot_manifest_requires_its_own_approval(self):
        with TemporaryDirectory() as directory:
            archive = Path(directory)
            manifest = archive / "manifest.json"
            manifest.write_bytes(b"not an approved manifest")
            report = run_interface_fixture(self.fixture, None, charter_archive=archive,
                                           coloroot_manifest=manifest)
        coloroot = report["adapters"]["coloroot"]
        self.assertEqual(coloroot["status"], "infrastructure_error")
        self.assertIn("independently approved CR03 package manifest SHA-256", coloroot["detail"])
        self.assertFalse(report["parity_passed"])

    def test_malformed_case_is_an_infrastructure_error_before_loading_wasm(self):
        with TemporaryDirectory() as directory:
            archive = Path(directory)
            manifest, case = archive / "manifest.json", archive / "case.json"
            manifest.touch()
            case.write_bytes(b"[]")
            approved = sha256(b"[]").hexdigest()
            report = run_interface_fixture(self.fixture, None, charter_archive=archive,
                                           coloroot_manifest=manifest, coloroot_case=case,
                                           coloroot_case_sha256=approved)
        self.assertEqual(report["adapters"]["coloroot"]["status"], "infrastructure_error")
        self.assertIn("issuance transaction as hex", report["adapters"]["coloroot"]["detail"])
        self.assertEqual(report["shared_verified"], [])

    def test_case_rejects_issuance_with_the_right_length_but_wrong_txid(self):
        with TemporaryDirectory() as directory:
            case = Path(directory) / "case.json"
            inert_case = json.dumps({"transaction_hex": "00" * COLOROOT_ISSUANCE_BYTES}).encode()
            case.write_bytes(inert_case)
            with self.assertRaisesRegex(ValueError, "exact CR03 issuance"):
                read_coloroot_case(case, sha256(inert_case).hexdigest())

    def test_case_pin_mismatch_precedes_decoding_invalid_json(self):
        with TemporaryDirectory() as directory:
            case = Path(directory) / "case.json"
            case.write_bytes(b"\xff")
            with self.assertRaisesRegex(ValueError, "differs from its independently approved digest"):
                read_coloroot_case(case, "44" * 32)

    def test_wrong_case_pin_is_reported_through_cli_without_running_coloroot(self):
        with TemporaryDirectory() as directory:
            archive = Path(directory)
            manifest, case = archive / "manifest.json", archive / "case.json"
            previous = b'{"transaction_hex":"00","params":{},"recognize":{"status":"Match"}}'
            case.write_bytes(previous.replace(b'"Match"', b'"NoMatch"'))
            manifest.touch()
            stdout = StringIO()
            with redirect_stdout(stdout):
                status = main(["--interface-parity", "--charter-archive", str(archive),
                               "--coloroot-manifest", str(manifest), "--coloroot-case", str(case),
                               "--coloroot-case-sha256", sha256(previous).hexdigest()])
        report = json.loads(stdout.getvalue())
        coloroot = report["adapters"]["coloroot"]
        self.assertEqual(status, 1)
        self.assertEqual(coloroot["status"], "infrastructure_error")
        self.assertIn("independently approved digest", coloroot["detail"])
        self.assertEqual(report["shared_verified"], [])
        self.assertFalse(report["parity_passed"])

    def test_case_and_independent_digest_are_paired_before_exercising_either_adapter(self):
        with self.assertRaisesRegex(ValueError, "supplied together"):
            run_interface_fixture(self.fixture, self.fail, coloroot_manifest=Path("unused"),
                                  coloroot_case=Path("unopened"))
        with self.assertRaisesRegex(ValueError, "supplied together"):
            run_interface_fixture(self.fixture, self.fail, coloroot_manifest=Path("unused"),
                                  coloroot_case_sha256="44" * 32)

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
