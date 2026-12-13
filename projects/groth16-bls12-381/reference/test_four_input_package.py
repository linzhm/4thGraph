"""Check local build and approval boundaries for the four-input test package."""

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.workflow.project_contract import ContractError
from four_input_package import open_approved_package


DRIVER = Path(__file__).with_name("four_input_package.py")


class FourInputPackageTests(unittest.TestCase):
    def test_manifest_must_match_explicit_approval(self):
        with TemporaryDirectory() as tmp:
            build = Path(tmp) / "build"
            package = build / "package"
            package.mkdir(parents=True)
            (package / "manifest.json").write_text("{}")
            with self.assertRaises(ContractError) as context:
                open_approved_package(build, "0" * 64)
            self.assertEqual(context.exception.status, "UnapprovedManifest")

    def test_replay_requires_explicit_approval(self):
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / "report"
            result = subprocess.run([sys.executable, DRIVER, "--replay", "--build-dir", tmp,
                                     "--output", output], text=True, capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn("--replay requires --build-dir and --approved-sha256", result.stderr)
            self.assertFalse(output.exists())

    def test_build_does_not_reuse_output_directory(self):
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / "existing"
            output.mkdir()
            sentinel = output / "build-report.json"
            sentinel.write_text("previous result")
            result = subprocess.run([sys.executable, DRIVER, "--output", output],
                                    text=True, capture_output=True)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(sentinel.read_text(), "previous result")
            self.assertEqual([entry.name for entry in output.iterdir()], [sentinel.name])


if __name__ == "__main__":
    unittest.main()
