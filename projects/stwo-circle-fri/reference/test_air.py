"""Focused tests of the native square AIR transcript and both authenticated openings."""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from air_profile import AirStatement, air_packet
from lock_record import require_recorded_lock
from verify import PROJECT, accepts
from verify_air import ENTRY, FIXTURE, generate, reference_values

RELEASE = FIXTURE.parent
CLI = PROJECT / "reference/verify_air.py"


def run(*arguments):
    return subprocess.run([sys.executable, *map(str, arguments)], check=True, capture_output=True, text=True).stdout


class StwoSquareAirTests(unittest.TestCase):
    def setUp(self):
        self.fixture = json.loads(FIXTURE.read_bytes())
        self.raw = self.fixture["statement"]
        self.statement = AirStatement.parse(self.raw)
        self.packet = air_packet(self.fixture["native_proof"], self.statement)

    def test_native_transcript_oods_and_fri_answer(self):
        reference = reference_values(self.statement, self.packet)
        self.assertEqual(reference, self.fixture["reference"])
        self.assertNotEqual(reference["air_quotient"], [0] * 4)

    def test_build_rejects_changed_air_inputs_and_oods_samples(self):
        wrong_public = {**self.raw, "offset": self.raw["offset"] + 1}
        self.assertNotEqual(AirStatement.parse(wrong_public).transcript().public_digest,
                            self.statement.transcript().public_digest)
        wrong_trace = deepcopy(self.raw)
        wrong_trace["samples"][0][1][0] += 1
        wrong_composition = deepcopy(self.raw)
        wrong_composition["samples"][1][4][0] += 1
        for raw in (wrong_public, wrong_trace, wrong_composition):
            with self.assertRaisesRegex(ValueError, "OODS quotient"):
                generate(AirStatement.parse(raw))

    def test_native_layout_requires_empty_preprocessed_tree_and_all_columns(self):
        proof = self.fixture["native_proof"]
        for key in ("commitments", "queried_values"):
            wrong = deepcopy(proof)
            if key == "commitments":
                wrong[key][0][0] ^= 1
            else:
                wrong[key][2].pop()
            with self.assertRaisesRegex(ValueError, "fixed configuration"):
                air_packet(wrong, self.statement)

    def test_forth_entry_rebuilds_and_replays(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            source, binary, witness = (output / name for name in ("air.fth", "lock.bin", "unlock.bin"))
            run(CLI, "generate", "--output", source, "--unlock-output", witness)
            run("-m", "fourthgraph.cli", "script-build", source, "--entry", ENTRY, "--output", binary)
            lock, unlock = binary.read_bytes(), witness.read_bytes()
        require_recorded_lock(lock, RELEASE)
        self.assertEqual(unlock, (RELEASE / "unlock.bin").read_bytes())
        self.assertTrue(accepts(lock, unlock))
        result = json.loads(run(CLI, "check"))
        archive = json.loads((RELEASE / "replay.json").read_bytes())
        self.assertEqual(result, {key: archive[key] for key in result})


if __name__ == "__main__":
    unittest.main()
