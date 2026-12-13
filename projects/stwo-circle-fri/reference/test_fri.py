"""Exercise Stwo's fixed Circle FRI proof through the public Script build entry."""

from hashlib import blake2s
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.bsv.evaluate import ScriptError, evaluate

from lock_record import require_recorded_lock
from verify import PROJECT

RELEASE = PROJECT / "versions/v0.1.0"
VERIFY = PROJECT / "reference/verify.py"


def run(*arguments):
    return subprocess.run([sys.executable, *map(str, arguments)], check=True, capture_output=True, text=True).stdout


def build(output, *options):
    source = output / "verifier.fth"
    lock = output / "lock.bin"
    run(VERIFY, "generate", "--output", source, *options)
    run("-m", "fourthgraph.cli", "script-build", source, "--entry", "stwo-fri-lock", "--output", lock)
    return lock.read_bytes()


def sampled_query(statement):
    def digest(value):
        return blake2s(value).digest()

    circle = digest(bytes(32) + bytes.fromhex(statement["circle_root"]))
    line = digest(circle + bytes.fromhex(statement["line_root"]))
    final = b"".join(x.to_bytes(4, "little") for x in statement["final_constant"])
    return digest(digest(line + final) + bytes(5))[0] & 7


class StwoCircleFriTests(unittest.TestCase):
    def test_public_build_and_witness_replay_match_archive(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            witness = output / "unlock.bin"
            lock = build(output, "--unlock-output", witness)
            unlock = witness.read_bytes()
        require_recorded_lock(lock, RELEASE)
        self.assertEqual(unlock, (RELEASE / "unlock.bin").read_bytes())
        self.assertEqual(evaluate(unlock + lock), ([b"\x01"], []))
        replay = json.loads(run(VERIFY, "check"))
        archive = json.loads((RELEASE / "replay.json").read_bytes())
        self.assertEqual(replay, {key: archive[key] for key in replay})

    def test_same_query_and_commitments_with_wrong_final_constant(self):
        fixture = json.loads((RELEASE / "fixture.json").read_bytes())
        query = fixture["reference"]["query"]
        self.assertEqual(sampled_query(fixture["statement"]), query)
        fixture["statement"]["final_constant"][0] += 14
        # This fixed change preserves the sampled position, both Merkle roots,
        # and both fold challenges. The terminal comparison must still fail.
        self.assertEqual(sampled_query(fixture["statement"]), query)
        with TemporaryDirectory() as directory:
            output = Path(directory)
            changed = output / "changed.json"
            changed.write_text(json.dumps(fixture), encoding="utf-8")
            lock = build(output, "--fixture", changed)
        with self.assertRaisesRegex(ScriptError, r"EQUALVERIFY"):
            evaluate((RELEASE / "unlock.bin").read_bytes() + lock)
