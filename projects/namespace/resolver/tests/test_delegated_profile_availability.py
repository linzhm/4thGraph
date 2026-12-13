"""An unavailable profile must fail explicitly without masking dependencies."""
import builtins
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest import TestCase, mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "fourthgraph" / "namespace"))
from bsv_offchain_authority import verify_authority


class DelegatedProfileAvailabilityTests(TestCase):
    def test_unavailable_profile_has_actionable_error(self):
        original = builtins.__import__

        def fail_profile(name, *args, **kwargs):
            if name == "bsv_delegated_resolution":
                raise ModuleNotFoundError("missing profile", name=name)
            return original(name, *args, **kwargs)

        with mock.patch("builtins.__import__", side_effect=fail_profile):
            with self.assertRaisesRegex(ValueError, "ordinary delegated authority is not available"):
                verify_authority(SimpleNamespace(), "pay.mo", b"", target="11" * 32, height=1)

    def test_dependency_failure_is_not_reported_as_missing_profile(self):
        original = builtins.__import__

        def fail_nested(name, *args, **kwargs):
            if name == "bsv_delegated_resolution":
                raise ModuleNotFoundError("missing dependency", name="some_dependency")
            return original(name, *args, **kwargs)

        with mock.patch("builtins.__import__", side_effect=fail_nested):
            with self.assertRaises(ModuleNotFoundError) as raised:
                verify_authority(SimpleNamespace(), "pay.mo", b"", target="11" * 32, height=1)
        self.assertEqual(raised.exception.name, "some_dependency")
