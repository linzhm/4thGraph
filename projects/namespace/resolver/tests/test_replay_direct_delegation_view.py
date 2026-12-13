"""Validate phase availability independently of evidence verification."""

from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "research"), str(ROOT / "fourthgraph" / "namespace"), str(ROOT / "python")]
import replay_direct_delegation as replay


class DelegationViewPhases(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "view.json"

    def read(self, schema, phases, requested=None, *, bad_digest=False):
        view = {"schema": schema, "genesis": "fixture", "checkpoint": {}, "root_outpoint": {},
                "headers": [], "transaction_counts": {}, "views": {phase: {} for phase in phases}}
        raw = json.dumps(view).encode()
        self.path.write_bytes(raw)
        return replay._approved_view(self.path, "00" * 32 if bad_digest else sha256(raw).hexdigest(), requested)

    def test_signed_view_accepts_current_prefix_and_optional_later_phases(self):
        base = {"settlement", "delegated", "renewed", "current"}
        for optional in (set(), {"child_transfer"}, {"expiry"}, {"child_transfer", "expiry"}):
            with self.subTest(optional=optional):
                phases = base | optional
                for phase in phases:
                    self.assertEqual(set(self.read(replay.SIGNED_VIEW_SCHEMA, phases, phase)["views"]), phases)

    def test_absent_requested_phase_and_invalid_phase_sets_fail(self):
        base = {"settlement", "delegated", "renewed", "current"}
        for missing in ("child_transfer", "expiry"):
            with self.subTest(requested=missing), self.assertRaisesRegex(ValueError, "requested phase is absent"):
                self.read(replay.SIGNED_VIEW_SCHEMA, base, missing)
        for phases in (base - {"renewed"}, base | {"unknown"}):
            with self.subTest(phases=phases), self.assertRaisesRegex(ValueError, "wrong phases"):
                self.read(replay.SIGNED_VIEW_SCHEMA, phases)
        with self.assertRaisesRegex(ValueError, "digest"):
            self.read(replay.SIGNED_VIEW_SCHEMA, base, bad_digest=True)

    def test_ordinary_view_still_requires_exact_full_phase_set(self):
        base = {"settlement", "delegated", "renewed", "current"}
        full = base | {"expiry"}
        self.read(replay.VIEW_SCHEMA, full, "expiry")
        for phases in (base, full | {"child_transfer"}):
            with self.subTest(phases=phases), self.assertRaisesRegex(ValueError, "wrong phases"):
                self.read(replay.VIEW_SCHEMA, phases)


if __name__ == "__main__":
    unittest.main()
