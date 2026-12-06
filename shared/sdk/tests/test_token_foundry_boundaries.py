"""Check the Foundry SDK and receipt planning through production packaging."""

from io import BytesIO
from pathlib import Path
from runpy import run_path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from shared.token_foundry import (
    AcceptedOutput, Adapter, AdapterPin, MissingReceiptPrerequisite, PrepareReceipt,
    ReuseVerifiedReceipt, UnsupportedCapability,
)


ROOT = Path(__file__).resolve().parents[3]
CLIENT = Path("projects/spv-token/client")
BUILDER = CLIENT / "build_cli.py"
PRODUCTION = (
    Path("shared/token_foundry.py"), Path("shared/transaction.py"),
    CLIENT / "foundry_signing.py", CLIENT / "foundry_receipt.py",
)
TEST_KIT = (
    Path("shared/sdk/tests/foundry_readiness.py"),
    Path("shared/sdk/tests/run_token_foundry.py"),
    Path("shared/sdk/tests/token_foundry_lifecycle.json"),
)
ARCHIVE_PROBE = """
import sys
from importlib.util import find_spec

archive = sys.argv[1]
sys.path[:0] = [archive, archive + "/projects/spv-token/client"]
import foundry_receipt
import foundry_signing
import shared.token_foundry as sdk

assert all(module.__file__.startswith(archive + "/") for module in (sdk, foundry_receipt, foundry_signing))
assert find_spec("foundry_readiness") is None
assert find_spec("run_token_foundry") is None
pin = sdk.AdapterPin("spv-token", "ab" * 32, "cd" * 32)
adapter = foundry_signing.transfer_signing_adapter(pin, pin)
assert adapter.capabilities == ((sdk.Operation.TRANSFER, sdk.Phase.PREPARE),)
assert not adapter.can_prepare_received_output
output = sdk.AcceptedOutput("12" * 32 + ":0", "34" * 32, pin.profile_sha256)
planner = sdk.Adapter(pin, pin, {}, receipt_planner=lambda target: sdk.PrepareReceipt(target, ("local:parent",)))
assert planner.prepare_received_output(output).input_refs == ("local:parent",)
templates = sdk.Adapter(pin, pin, {
    (sdk.Operation.BUILD_LOCK, sdk.Phase.PREPARE): lambda _: {"status": "Built", "lock": "51"},
    (sdk.Operation.RECOGNIZE, sdk.Phase.VALIDATE): lambda _: {"status": "Match", "parameters": "01"},
})
built = templates.dispatch("build_lock", "prepare", {})
matched = templates.dispatch("recognize", "validate", {})
assert isinstance(built, sdk.TemplateResult) and isinstance(matched, sdk.TemplateResult)
assert built.pin == matched.pin == pin
assert (built.status, built.original["lock"]) == ("Built", "51")
assert (matched.status, matched.original["parameters"]) == ("Match", "01")
try:
    templates.dispatch("receive", "validate", {})
except sdk.UnsupportedCapability:
    pass
else:
    raise AssertionError("template recognition must not register receipt validation")
"""


class PackageBoundaryTests(unittest.TestCase):
    def test_production_archive_loads_foundry_without_test_kit(self):
        builder = run_path(str(ROOT / BUILDER))
        with TemporaryDirectory() as work:
            root = Path(work)
            for path in (*PRODUCTION, *TEST_KIT):
                copy = root / path
                copy.parent.mkdir(parents=True, exist_ok=True)
                copy.write_bytes((ROOT / path).read_bytes())
            # The existing builder expects these demo members. The probe imports only SDK modules.
            demo = root / builder["DEMO_DIR"]
            demo.mkdir(parents=True)
            for member in ("packets.json.xz", "summary.json"):
                (demo / member).write_bytes(b"inert")
            archive = root / "charter"
            builder["build"](root, archive)
            with ZipFile(BytesIO(archive.read_bytes())) as packed:
                names = set(packed.namelist())
            self.assertTrue({path.as_posix() for path in PRODUCTION} <= names)
            self.assertFalse(any(name.startswith("shared/sdk/tests/") for name in names))
            probe = subprocess.run([sys.executable, "-ISB", "-c", ARCHIVE_PROBE, str(archive)],
                                   capture_output=True, text=True, timeout=10)
            self.assertEqual(probe.returncode, 0, probe.stderr)


class ReceivedOutputPlanTests(unittest.TestCase):
    pin = AdapterPin("inert", "ab" * 32, "cd" * 32)
    output = AcceptedOutput("12" * 32 + ":1", "34" * 32, pin.profile_sha256)

    def test_three_outcomes_and_unsupported_are_distinct(self):
        unsupported = Adapter(self.pin, self.pin, {})
        with self.assertRaises(UnsupportedCapability):
            unsupported.prepare_received_output(self.output)
        self.assertFalse(unsupported.can_prepare_received_output)
        for plan in (ReuseVerifiedReceipt(self.output, "local:receipt"), PrepareReceipt(self.output, ("local:wire",)),
                     MissingReceiptPrerequisite(self.output, ("local:predecessor-receipt",))):
            with self.subTest(plan=plan):
                adapter = Adapter(self.pin, self.pin, {}, receipt_planner=lambda _: plan)
                self.assertTrue(adapter.can_prepare_received_output)
                self.assertEqual(adapter.capabilities, ())
                self.assertEqual(adapter.prepare_received_output(self.output), plan)

    def test_target_and_local_references_are_bound(self):
        wrong_vout = AcceptedOutput("12" * 32 + ":2", "34" * 32, self.pin.profile_sha256)
        wrong_profile = AcceptedOutput(self.output.outpoint, self.output.output_sha256, "00" * 32)
        planner = Adapter(self.pin, self.pin, {}, receipt_planner=lambda _: PrepareReceipt(wrong_vout, ("local:wire",)))
        with self.assertRaisesRegex(ValueError, "different profile"):
            planner.prepare_received_output(wrong_profile)
        with self.assertRaisesRegex(ValueError, "different output"):
            planner.prepare_received_output(self.output)
        empty = Adapter(self.pin, self.pin, {}, receipt_planner=lambda output: PrepareReceipt(output, ()))
        with self.assertRaisesRegex(ValueError, "explicit local references"):
            empty.prepare_received_output(self.output)

    def test_canonical_target_uses_uint32_output_index(self):
        for outpoint in ("12" * 32 + ":00", "12" * 32 + ":4294967296"):
            with self.subTest(outpoint=outpoint), self.assertRaisesRegex(ValueError, "canonical display outpoint"):
                AcceptedOutput(outpoint, self.output.output_sha256, self.pin.profile_sha256)


if __name__ == "__main__":
    unittest.main()
