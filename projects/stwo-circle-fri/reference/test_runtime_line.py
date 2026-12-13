"""Check the line draw and its binding on the same native square AIR proof."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.bsv.script import push

from air_profile import AirStatement
from circle_profile import HASH_BYTES, P, digest, draw, qm_bytes
from test_runtime_circle import compile_source, run
from lock_record import require_recorded_lock
from verify import PROJECT, accepts
from verify_runtime_circle import BASELINE, CIRCLE_CANDIDATE, ENTRY, FIXTURE, FRI_ENTRY, RuntimeCircleScript, RuntimeFriScript

CANDIDATE = PROJECT / "versions/v0.5.0"
CLI = PROJECT / "reference/verify_runtime_circle.py"


class RuntimeLineTests(unittest.TestCase):
    def setUp(self):
        self.fixture = json.loads(FIXTURE.read_bytes())
        self.statement = AirStatement.parse(self.fixture["statement"])
        self.prefix = self.statement.transcript().pcs.prefix_digest
        self.unlock = (BASELINE / "unlock.bin").read_bytes()

    def test_script_chains_the_circle_state_into_the_native_line_draw(self):
        script = RuntimeFriScript()
        prefix = script.graph.packet_slice(script.packet, 0, HASH_BYTES)
        circle_root = script.graph.packet_slice(script.packet, HASH_BYTES, HASH_BYTES)
        line_root = script.graph.packet_slice(script.packet, 2 * HASH_BYTES, HASH_BYTES)
        circle_state = script.parent_hash(prefix, circle_root)
        actual = script.encode(script.line_challenge(circle_state, line_root))
        expected = qm_bytes(self.fixture["reference"]["line_alpha"])
        script.checks.append(script.op("OP_EQUAL", actual, expected))
        entry = "line-draw-test"
        lock = compile_source(script.render(entry, 3 * HASH_BYTES), entry)
        self.assertTrue(accepts(lock, push(self.prefix + self.statement.circle_root + self.statement.line_root)))

    def test_changing_only_the_line_transcript_input_fails_the_fold(self):
        def changed_root(root):
            return bytes([root[0] ^ 1]) + root[1:]

        class ChangedLineTranscript(RuntimeFriScript):
            def line_challenge(self, circle_state, line_root):
                return super().line_challenge(circle_state, changed_root(line_root))

        circle_state = digest(self.prefix + self.statement.circle_root)
        line_state = digest(circle_state + changed_root(self.statement.line_root))
        block = draw(line_state, 0)
        words = [int.from_bytes(block[i:i + 4], "little") for i in range(0, HASH_BYTES, 4)]
        self.assertTrue(all(word < 2 * P for word in words))
        self.assertNotEqual([word % P for word in words[:4]], self.fixture["reference"]["line_alpha"])
        lock = compile_source(ChangedLineTranscript().generate(self.statement), FRI_ENTRY)
        # The roots used for opening authentication and the unlock stay identical.
        self.assertFalse(accepts(lock, self.unlock))

    def test_normal_entry_rebuilds_the_candidate_and_preserves_the_baseline_bytes(self):
        legacy = compile_source(RuntimeCircleScript().generate(self.statement), ENTRY)
        require_recorded_lock(legacy, CIRCLE_CANDIDATE)
        with TemporaryDirectory() as directory:
            output = Path(directory)
            source, lock_file = output / "runtime.fth", output / "lock.bin"
            run(CLI, "generate", "--line-runtime", "--output", source)
            run("-m", "fourthgraph.cli", "script-build", source, "--entry", FRI_ENTRY, "--output", lock_file)
            lock = lock_file.read_bytes()
        require_recorded_lock(lock, CANDIDATE)
        self.assertTrue(accepts(lock, self.unlock))
        result = json.loads(run(CLI, "check", "--line-runtime"))
        archive = json.loads((CANDIDATE / "replay.json").read_bytes())
        self.assertEqual(result, {key: archive[key] for key in result})
        self.assertEqual(result["lock_delta_bytes"], len(lock) - len(legacy))


if __name__ == "__main__":
    unittest.main()
