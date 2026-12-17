"""Missing-source regressions. No host, signer, node or synthetic success."""
import json
from pathlib import Path
import unittest

from bsv_direct_delegation import DELEGATED_LOOKUP_SCHEMA, _current_heads
from bsv_direct_lookup import DIRECT_PROFILE
from bsv_saved_delegation import read_saved

REPORT = Path(__file__).resolve().parents[1] / "docs/measurements/signed-direct-delegation-2026-12-08.json"
VIEWS = json.loads(REPORT.read_bytes())["observed"]["views"]


class MissingSource(unittest.TestCase):
    def test_cannot_answer_from_summary_or_wrong_view(self):
        view = VIEWS["current"]
        lane = dict(schema=DELEGATED_LOOKUP_SCHEMA, target=view["target"],
                    beef_b64="missing", blocks=[None])
        packet = dict(authorization={}, snapshot={}, proof={})
        for source, record in [(None, packet), (lane, None), (lane, {}),
                               (lane, dict(packet, authorization=None)),
                               (dict(lane, target=VIEWS["child_transfer"]["target"]), packet),
                               (dict(lane, blocks=[]), packet), (dict(lane, beef_b64=None), packet)]:
            with self.subTest(source=source, record=record):
                route = dict(profile=DIRECT_PROFILE, delegation=source)
                result = read_saved(None, {"view": view}, "api.pay.mo", "A", route, record,
                                    time_low=1004, time_high=1004)
                self.assertEqual(result, dict(status="evidence_unavailable", **view))

    def test_no_local_selection(self):
        self.assertEqual(read_saved(None, None, "api.pay.mo", "A", None, None,
                                    time_low=1004, time_high=1004),
                         {"status": "evidence_unavailable"})

    def test_partial_coverage_rejected_before_reading_blocks(self):
        view = VIEWS["current"]
        for count in (0, 3, 5):
            with self.assertRaisesRegex(ValueError, "coverage must run"):
                _current_heads(None, view, 122, [None] * count, {}, [])
