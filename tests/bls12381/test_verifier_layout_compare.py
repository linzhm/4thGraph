"""Reject comparisons that silently mix proof fixtures or source contracts."""
import importlib.util
from pathlib import Path
import sys
import unittest

REFERENCE = Path(__file__).resolve().parents[2] / "projects/groth16-bls12-381/reference"
sys.path.insert(0, str(REFERENCE))
spec = importlib.util.spec_from_file_location("compare_layouts", REFERENCE / "compare_layouts.py")
compare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compare)


class ComparisonIdentityTests(unittest.TestCase):
    def test_requires_identical_fixture_key_and_source(self):
        original = {name: name for name in ("fixture_sha256", "verification_key_sha256", "input_sources_sha256",
                                            "transaction_version", "source_sha256", "source_modules", "entry",
                                            "stack_schedule")}
        compare.require_same_fixture((original, dict(original)))
        for field in original:
            other = dict(original, **{field: "different"})
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                compare.require_same_fixture((original, other))

    def test_missing_identity_rejected(self):
        with self.assertRaisesRegex(ValueError, "fixture_sha256"):
            compare.require_same_fixture(({}, {}))
