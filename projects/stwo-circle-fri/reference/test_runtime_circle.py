"""Focused tests of the runtime Circle draw on the archived square AIR fixture."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.bsv.script import push
from fourthgraph.compiler.script.builder import ScriptBuilder

from air_profile import AirStatement
from circle_profile import HASH_BYTES, P, digest, draw, le, qm_bytes
from lock_record import require_recorded_lock
from verify import FORTH, PROJECT, accepts
from verify_runtime_circle import BASELINE, ENTRY, FIXTURE, RuntimeCircleScript

CANDIDATE = PROJECT / "versions/v0.4.0"
CLI = PROJECT / "reference/verify_runtime_circle.py"


def run(*arguments):
    return subprocess.run([sys.executable, *map(str, arguments)], check=True, capture_output=True, text=True).stdout


def compile_source(source, entry):
    return ScriptBuilder(source, source_path=FORTH).emit(entry)


class RuntimeCircleTests(unittest.TestCase):
    def setUp(self):
        self.fixture = json.loads(FIXTURE.read_bytes())
        self.statement = AirStatement.parse(self.fixture["statement"])
        self.prefix = self.statement.transcript().pcs.prefix_digest
        self.unlock = (BASELINE / "unlock.bin").read_bytes()

    def test_runtime_hash_and_draw_match_the_native_circle_alpha(self):
        script = RuntimeCircleScript()
        prefix = script.graph.packet_slice(script.packet, 0, HASH_BYTES)
        root = script.graph.packet_slice(script.packet, HASH_BYTES, HASH_BYTES)
        actual = script.encode(script.circle_challenge(prefix, root))
        expected = qm_bytes(self.fixture["reference"]["circle_alpha"])
        script.checks.append(script.op("OP_EQUAL", actual, expected))
        lock = compile_source(script.render("circle-draw-test", 2 * HASH_BYTES), "circle-draw-test")
        self.assertTrue(accepts(lock, push(self.prefix + self.statement.circle_root)))

    def test_draw_reduces_limbs_and_rejects_an_out_of_range_unused_word(self):
        script = RuntimeCircleScript()
        limbs = script.encode(script.decode_first_draw(script.packet))
        script.checks.append(script.op("OP_EQUAL", limbs, qm_bytes([7, 9, 11, 13])))
        lock = compile_source(script.render("circle-rejection-test", HASH_BYTES), "circle-rejection-test")
        accepted = b"".join(map(le, [P + 7, 9, 11, 13, 0, 0, 0, 2 * P - 1]))
        self.assertTrue(accepts(lock, push(accepted)))
        self.assertFalse(accepts(lock, push(accepted[:-4] + le(2 * P))))

    def test_same_native_witness_fails_when_the_runtime_prefix_changes(self):
        class ChangedPrefix(RuntimeCircleScript):
            def circle_challenge(self, prefix_digest, circle_root):
                changed = bytes([prefix_digest[0] ^ 1]) + prefix_digest[1:]
                return super().circle_challenge(changed, circle_root)

        changed = bytes([self.prefix[0] ^ 1]) + self.prefix[1:]
        changed_block = draw(digest(changed + self.statement.circle_root), 0)
        words = [int.from_bytes(changed_block[i:i + 4], "little") for i in range(0, HASH_BYTES, 4)]
        self.assertTrue(all(word < 2 * P for word in words))
        self.assertNotEqual([word % P for word in words[:4]], self.fixture["reference"]["circle_alpha"])
        lock = compile_source(ChangedPrefix().generate(self.statement), ENTRY)
        self.assertFalse(accepts(lock, self.unlock))

    def test_candidate_lock_rebuilds_and_uses_the_archived_unlock(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            source, lock_file = output / "runtime.fth", output / "lock.bin"
            run(CLI, "generate", "--output", source)
            run("-m", "fourthgraph.cli", "script-build", source, "--entry", ENTRY, "--output", lock_file)
            lock = lock_file.read_bytes()
        require_recorded_lock(lock, CANDIDATE)
        self.assertTrue(accepts(lock, self.unlock))
        result = json.loads(run(CLI, "check"))
        archive = json.loads((CANDIDATE / "replay.json").read_bytes())
        self.assertEqual(result, {key: archive[key] for key in result})


if __name__ == "__main__":
    unittest.main()
