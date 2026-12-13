"""Regression checks for the two Plonky3 SHA-256 FRI Script profiles."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.verification.stark.cli import (
    build_artifacts, check, controls, digest, fixture, publish_output, script_verdict,
)
from fourthgraph.verification.stark.proof import BABYBEAR, GOLDILOCKS, GOLDILOCKS_RUNNING_SUM

PROJECTS = Path(__file__).resolve().parents[1] / "projects"


class StarkVerifierTests(unittest.TestCase):
    def test_running_sum_rejects_fibonacci_proof_with_same_public_values(self):
        project = PROJECTS / "goldilocks-stark-verifier"
        public, proof = fixture(project)["valid"]
        build = build_artifacts(GOLDILOCKS_RUNNING_SUM, project / "verifier.fth", public, proof)

        self.assertEqual(build.report["public_input_order"], ("step", "initial", "result"))
        self.assertEqual(build.report["transcript_domain"], "4thgraph/running-sum-stark/v1/goldilocks")
        self.assertFalse(script_verdict(build.lock, build.unlock))

    def test_generate_rejects_binary_only_output_directories(self):
        for name in ("lock.bin", "unlock.bin"):
            with self.subTest(artifact=name), TemporaryDirectory() as temporary:
                output = Path(temporary)
                existing = output / name
                existing.write_bytes(b"existing binary")
                with self.assertRaisesRegex(ValueError, "no source or report"):
                    publish_output(output, {"verifier.fth": b"new source"})
                self.assertEqual(existing.read_bytes(), b"existing binary")
                self.assertFalse((output / "verifier.fth").exists())

    def test_output_rejects_conflicting_artifacts_and_preserves_replay(self):
        artifacts = {"verifier.fth": b"forth", "lock.bin": b"lock", "unlock.bin": b"unlock"}
        report = {"forth_sha256": digest(b"forth"), "lock_sha256": digest(b"lock"),
                  "unlock_sha256": digest(b"unlock")}
        with TemporaryDirectory() as temporary:
            output = Path(temporary)
            publish_output(output, artifacts, command="replay", report=report)
            saved = (output / "replay.json").read_bytes()
            with self.assertRaisesRegex(ValueError, "Choose another --output"):
                publish_output(output, {**artifacts, "lock.bin": b"different lock"}, command="build", report=report)
            self.assertEqual((output / "lock.bin").read_bytes(), b"lock")
            self.assertFalse((output / "build.json").exists())

            (output / "verifier.fth").unlink()
            with self.assertRaisesRegex(ValueError, r"replay\.json conflicts"):
                publish_output(output, {"verifier.fth": b"different public statement"})
            publish_output(output, {"verifier.fth": b"forth"})
            publish_output(output, artifacts, command="build", report=report)
            self.assertEqual((output / "replay.json").read_bytes(), saved)

    def test_rebuild_and_verify_exported_proofs(self):
        for name, profile in (("plonky3", BABYBEAR), ("goldilocks", GOLDILOCKS)):
            with self.subTest(profile=profile.name):
                project = PROJECTS / f"{name}-stark-verifier"
                source = project / "verifier.fth"
                cases = fixture(project)
                build = build_artifacts(profile, source, *cases["valid"])

                versions = project / "versions"
                current = json.loads((versions / "index.json").read_text())["current"]
                release = versions / f"v{current}"
                previous = versions / "v0.1.0"
                self.assertEqual(build.forth, (release / "verifier.fth").read_text(encoding="utf-8"))
                self.assertEqual(build.lock, (release / "lock.bin").read_bytes())
                self.assertLess(len(build.lock), (previous / "lock.bin").stat().st_size)
                self.assertEqual(build.unlock, (previous / "unlock.bin").read_bytes())

                report = check(profile, source, cases, build.lock, build.unlock, controls(profile, cases))
                self.assertTrue(report["verdicts"]["valid"])
                self.assertTrue(report["verdicts"]["wrapping_statement"])
                self.assertFalse(report["verdicts"]["wrong_air_same_statement"])
