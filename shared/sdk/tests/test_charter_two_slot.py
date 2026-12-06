"""Single-output checks of the approved native Charter profile."""

from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from charter_two_slot import OUTPOINT, OUTPUT_SHA256, TWO_SLOT_PIN, two_slot_template_probe
from foundry_interfaces import BUILD, RECOGNIZE, run_interface_fixture
from shared.token_foundry import UnsupportedCapability


HERE = Path(__file__).resolve().parent
ARCHIVE = HERE.parents[2] / "projects/spv-token/fixtures/two-slot-lifecycle-regtest"
BUILDER = ARCHIVE.parents[1] / "client/build_cli.py"

ARCHIVE_PROBE = """
import dataclasses
from hashlib import sha256
from importlib.util import find_spec
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import ZipFile

archive = sys.argv[1]
configuration, codec_sha256, request = json.load(sys.stdin)
project = "/projects/spv-token/"
archive_bytes = Path(archive).read_bytes()
assert sha256(archive_bytes).hexdigest() == configuration["artifact_sha256"]
with ZipFile(BytesIO(archive_bytes)) as packed:
    codec = packed.read(project[1:] + "recursion/prepared_lifecycle_wire.py")
    assert sha256(codec).hexdigest() == codec_sha256
sys.path[:0] = [archive + path for path in (
    project + "client", "", project + "reference", project + "recursion",
    "/projects/groth16/reference",
)]
import foundry_templates
from shared.token_foundry import AdapterPin, UnsupportedCapability

assert foundry_templates.__file__.startswith(archive + "/")
assert find_spec("charter_two_slot") is None
pin = AdapterPin(**configuration)
policy = bytes.fromhex(pin.profile_sha256)
adapter = foundry_templates.two_slot_template_adapter(pin, pin, policy)
assert adapter.capabilities == (("build_lock", "prepare"), ("recognize", "validate"))
assert adapter.dispatch("build_lock", "prepare", {}).status == "InvalidParameters"
try:
    foundry_templates.two_slot_template_adapter(pin, pin, bytes(32))
except ValueError:
    pass
else:
    raise AssertionError("unapproved verifier policy was accepted")
try:
    adapter.dispatch("transfer", "assemble", {})
except UnsupportedCapability:
    pass
else:
    raise AssertionError("unsupported operation was accepted")
result = adapter.dispatch("build_lock", "prepare", request)
print(json.dumps({"pin": dataclasses.asdict(result.pin), "original": dict(result.original)}))
"""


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

    def test_production_archive_dispatches_the_same_build_without_test_kit(self):
        adapter, cases, _ = two_slot_template_probe(ARCHIVE)
        request, original = cases[BUILD]
        direct = adapter.dispatch(*BUILD, request)
        with TemporaryDirectory() as directory:
            target = Path(directory) / "charter"
            run_path(str(BUILDER))["build"](HERE.parents[2], target)
            expected_pin = asdict(TWO_SLOT_PIN)
            expected_pin["artifact_sha256"] = sha256(target.read_bytes()).hexdigest()
            self.assertNotEqual(expected_pin["artifact_sha256"], TWO_SLOT_PIN.artifact_sha256)
            probe = subprocess.run(
                [sys.executable, "-ISB", "-c", ARCHIVE_PROBE, str(target)],
                input=json.dumps((expected_pin, TWO_SLOT_PIN.artifact_sha256, request)),
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(probe.returncode, 0, probe.stderr)
        self.assertEqual(dict(direct.original), original)
        self.assertEqual(json.loads(probe.stdout), {"pin": expected_pin, "original": original})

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
