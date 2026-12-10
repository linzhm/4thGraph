"""Check both reference entrypoints without importing upstream dependencies."""

from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = {
    "381": ROOT / "projects/groth16-bls12-381/reference/prepare_nchain.py",
    "377": ROOT / "projects/groth16-bls12-377/reference/prepare_nchain_baseline.py",
}


def arguments(curve):
    return ["out.json", *(["--fixture", "fixture.json"] if curve == "377" else [])]


class NChainReferenceSourceTests(unittest.TestCase):
    def test_entrypoints_require_isolation_and_the_pinned_revision(self):
        for curve, script in SCRIPTS.items():
            for flags, error in (([], "isolated Python interpreter"), (["-I"], "nChain checkout at")):
                with self.subTest(curve=curve, flags=flags):
                    result = subprocess.run(
                        [sys.executable, *flags, str(script), *arguments(curve)],
                        cwd=ROOT, capture_output=True, text=True,
                    )
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn(error, result.stderr)

    def test_build_gets_only_committed_source(self):
        for curve, script in SCRIPTS.items():
            with self.subTest(curve=curve), TemporaryDirectory() as directory:
                checkout = Path(directory)
                source = checkout / "src"
                source.mkdir()
                (source / "label.txt").write_text("committed")
                subprocess.run(["git", "init", "-q", directory], check=True)
                subprocess.run(["git", "-C", directory, "add", "src"], check=True)
                subprocess.run([
                    "git", "-C", directory, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                    "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "commit", "-qm", "Fixture",
                ], check=True)
                revision = subprocess.check_output(
                    ["git", "-C", directory, "rev-parse", "HEAD"], text=True,
                ).strip()
                (source / "label.txt").write_text("working copy")
                (source / "note.txt").write_text("not committed")

                spec = spec_from_file_location(f"reference_{curve}", script)
                module = module_from_spec(spec)
                spec.loader.exec_module(module)
                isolated = SimpleNamespace(flags=SimpleNamespace(isolated=True), path=[])
                snapshots = []

                def inspect(*args):
                    snapshot = Path(isolated.path[0])
                    snapshots.append(snapshot)
                    self.assertEqual(args[-1], revision)
                    self.assertEqual(Path(isolated.path[1]), snapshot / "src")
                    self.assertEqual((snapshot / "src/label.txt").read_text(), "committed")
                    self.assertFalse((snapshot / "src/note.txt").exists())

                original_directory = Path.cwd()
                try:
                    os.chdir(checkout)
                    with patch.object(sys, "argv", [str(script), *arguments(curve)]), \
                            patch.object(module, "sys", isolated), \
                            patch.object(module, "NCHAIN_REVISION", revision), \
                            patch.object(module, "build", side_effect=inspect) as build:
                        module.main()
                        build.assert_called_once()
                finally:
                    os.chdir(original_directory)

                self.assertEqual(isolated.path, [])
                self.assertFalse(snapshots[0].exists())
