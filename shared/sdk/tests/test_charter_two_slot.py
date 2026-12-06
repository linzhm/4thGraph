"""Single-output checks of the approved native Charter profile."""

from hashlib import sha256
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from charter_two_slot import OUTPOINT, OUTPUT_SHA256, TWO_SLOT_PIN, two_slot_template_probe
from foundry_interfaces import BUILD, RECOGNIZE, run_interface_fixture
from shared.token_foundry import UnsupportedCapability


HERE = Path(__file__).resolve().parent
ARCHIVE = HERE.parents[2] / "projects/spv-token/fixtures/two-slot-lifecycle-regtest"


class CharterTemplateTests(unittest.TestCase):
    def test_both_native_results_match_the_approved_output(self):
        adapter, cases, evidence = two_slot_template_probe(ARCHIVE)
        self.assertEqual(adapter.pin, TWO_SLOT_PIN)
        self.assertEqual(evidence["outpoint"], OUTPOINT)
        for capability in (BUILD, RECOGNIZE):
            request, expected = cases[capability]
            with self.subTest(capability=capability):
                result = adapter.dispatch(*capability, request)
                self.assertEqual(dict(result.original), expected)
        result = adapter.dispatch(*BUILD, cases[BUILD][0])
        self.assertEqual(sha256(bytes.fromhex(result.original["txout"])).hexdigest(), OUTPUT_SHA256)
        with self.assertRaises(UnsupportedCapability):
            adapter.dispatch("transfer", "assemble", {})

    def test_rejects_changed_approval_input_before_loading_packets(self):
        read_bytes = Path.read_bytes

        def changed_summary(path):
            if path == ARCHIVE / "summary.json":
                return b"{}"
            self.assertNotEqual(path, ARCHIVE / "packets.json.xz")
            return read_bytes(path)

        with patch.object(Path, "read_bytes", changed_summary):
            with self.assertRaisesRegex(ValueError, "unapproved Charter summary digest"):
                two_slot_template_probe(ARCHIVE)

    def test_charter_template_passes_while_parity_stays_pending(self):
        fixture = json.loads((HERE / "token_foundry_lifecycle.json").read_text(encoding="utf-8"))

        def prior_smoke(*_):
            self.fail("template acceptance must not invoke the signing smoke")

        result = run_interface_fixture(fixture, prior_smoke, charter_archive=ARCHIVE)
        charter = result["adapters"]["charter"]
        self.assertEqual(charter["backend"], "native")
        self.assertEqual(charter["capabilities"]["build_lock/prepare"]["status"], "passed")
        self.assertEqual(charter["capabilities"]["recognize/validate"]["status"], "passed")
        self.assertEqual(result["adapters"]["coloroot"]["status"], "adapter_not_provided")
        self.assertEqual(result["script_verification"], "not_run")
        self.assertEqual(result["shared_verified"], [])
        self.assertFalse(result["parity_passed"])


if __name__ == "__main__":
    unittest.main()
