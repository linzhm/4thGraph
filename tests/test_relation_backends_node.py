"""Opt-in funded differential replay of one Forth relation through two backends.

Set FOURTHGRAPH_RELATION_REPLAY=1 and point FOURTHGRAPH_RELATION_ZKEY and
FOURTHGRAPH_RELATION_PTAU at a matching BLS12-381 test setup. Each case starts
an isolated raised-profile BSV Node using tools/verify_node.sh. The Groth16
circuit has *no private business input*: this tests proof construction and
transaction binding, not witness privacy. Never use an untrusted test setup in
production.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
ENABLED = os.environ.get("FOURTHGRAPH_RELATION_REPLAY") == "1"


@unittest.skipUnless(ENABLED, "requires opt-in BSV Node replay and external test setup")
class RelationBackendsNodeTests(unittest.TestCase):
    def test_forth_relation_script_and_groth16_against_real_inputs(self):
        from fourthgraph.replay.workflow import TestKeys

        zkey = Path(os.environ["FOURTHGRAPH_RELATION_ZKEY"]).resolve(strict=True)
        ptau = Path(os.environ["FOURTHGRAPH_RELATION_PTAU"]).resolve(strict=True)
        source = ROOT / "projects/proof-counter/verify-state.fth"
        with TemporaryDirectory(prefix="4thgraph-relation-node-test-") as temporary:
            folder = Path(temporary)
            keys = folder / "keys.json"
            keys.write_text(json.dumps({name: value.hex() for name, value in TestKeys().public.items()}))
            for current, next_state, route in ((19, 20, 1), (2**32 - 1, 0, 0)):
                builds = []
                for backend in ("script", "groth16"):
                    with self.subTest(current=current, backend=backend):
                        output = folder / f"{backend}-{current}.json"
                        command = ["bash", str(ROOT / "tools/verify_node.sh"), "--profile", "raised", "--",
                                   sys.executable, "-m", "fourthgraph.verification.plan", str(source),
                                   "--current", str(current), "--keys", str(keys), "--target", "chronicle-v2",
                                   "--replay", "--output", str(output)]
                        if backend == "groth16":
                            command.extend(["--policy", "require-groth16", "--groth16", str(zkey), str(ptau)])
                        else:
                            command.extend(["--policy", "allow-direct"])
                        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
                        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                        data = json.loads(output.read_text())
                        build, replay = data["build"], data["replay"]
                        self.assertTrue(build["selected"].startswith(backend), build["selected"])
                        self.assertEqual((replay["next"], replay["route"]), (next_state, route))
                        self.assertEqual(build["target"], "chronicle-v2")
                        for record in (replay["deployment"], replay["spend"], replay["foreign_spend"]):
                            self.assertTrue(record["bsv_node"]["mined"])
                            self.assertTrue(record["chain_gang"]["transaction"])
                        expected = {"wrong_terminal_with_recomputed_witness", "witness_from_another_outpoint"}
                        if backend == "groth16":
                            expected.add("proof_from_another_outpoint_with_correct_preimage")
                        self.assertEqual(set(replay["rejections"]), expected)
                        for record in replay["rejections"].values():
                            self.assertEqual(record["bsv_node"]["input_scripts"], [False])
                            self.assertFalse(record["chain_gang"]["transaction"])
                        builds.append(build)
                self.assertEqual(builds[0]["statement"], builds[1]["statement"])
                self.assertEqual(builds[0]["compilations"]["circuit"]["sha256"],
                                 builds[1]["compilations"]["circuit"]["sha256"])


if __name__ == "__main__":
    unittest.main()
