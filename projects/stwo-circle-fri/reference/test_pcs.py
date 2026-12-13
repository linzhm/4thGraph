"""Focused regression tests for the authenticated Stwo PCS-to-FRI handoff."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.bsv.script import push

from pcs_profile import PcsStatement, pcs_packet
from lock_record import require_recorded_lock
from verify import PROJECT, accepts
from verify_pcs import ENTRY, FIXTURE, reference_values

RELEASE = FIXTURE.parent
CLI = PROJECT / "reference/verify_pcs.py"


def run(*arguments):
    return subprocess.run([sys.executable, *map(str, arguments)], check=True, capture_output=True, text=True).stdout


def build(output, *options):
    source = output / "pcs.fth"
    lock = output / "lock.bin"
    run(CLI, "generate", "--output", source, *options)
    run("-m", "fourthgraph.cli", "script-build", source, "--entry", ENTRY, "--output", lock)
    return lock.read_bytes()


class StwoPcsTests(unittest.TestCase):
    def setUp(self):
        self.fixture = json.loads(FIXTURE.read_bytes())
        self.statement = PcsStatement.parse(self.fixture["statement"])
        self.packet = pcs_packet(self.fixture["native_proof"], self.statement)

    def test_stwo_transcript_and_quotient_match_the_same_neutral_polynomial(self):
        prior = json.loads((PROJECT / "versions/v0.1.0/fixture.json").read_bytes())
        reference = self.fixture["reference"]
        self.assertEqual(self.fixture["statement"]["pcs_root"], prior["statement"]["circle_root"])
        self.assertEqual(reference["coefficients"], prior["reference"]["coefficients"])
        computed = reference_values(self.statement, self.packet)
        self.assertEqual(computed, {key: reference[key] for key in computed})

    def test_forth_entry_and_witness_rebuild_and_replay(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            witness = output / "unlock.bin"
            lock = build(output, "--unlock-output", witness)
            unlock = witness.read_bytes()
        require_recorded_lock(lock, RELEASE)
        self.assertEqual(unlock, (RELEASE / "unlock.bin").read_bytes())
        self.assertTrue(accepts(lock, unlock))
        report = json.loads(run(CLI, "check"))
        archive = json.loads((RELEASE / "replay.json").read_bytes())
        self.assertEqual(report, {key: archive[key] for key in report})

    def test_changed_sample_at_same_query_breaks_the_bound_quotient(self):
        changed = self.fixture["statement"]
        changed["sampled_values"][0][0] += 1
        statement = PcsStatement.parse(changed)
        self.assertEqual(statement.pcs_root, self.statement.pcs_root)
        self.assertEqual(statement.transcript().query, self.statement.transcript().query)
        self.assertNotEqual(reference_values(statement, self.packet)["fri_answer"],
                            self.fixture["reference"]["fri_answer"])
        with self.assertRaisesRegex(ValueError, "differs from the public statement"):
            pcs_packet(self.fixture["native_proof"], statement)
        with TemporaryDirectory() as directory:
            output = Path(directory)
            altered = output / "altered.json"
            altered.write_text(json.dumps({"statement": changed}), encoding="utf-8")
            lock = build(output, "--fixture", altered)
        self.assertFalse(accepts(lock, push(self.packet)))

    def test_statement_cannot_supply_a_fri_query_value(self):
        changed = {**self.fixture["statement"], "query_value": self.fixture["reference"]["fri_answer"]}
        with self.assertRaisesRegex(ValueError, "complete .* statement"):
            PcsStatement.parse(changed)


if __name__ == "__main__":
    unittest.main()
