"""Defensive build-input tests for the pinned Rúnar adapter."""

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fourthgraph.verification import groth16_bn254 as verifier_backend


class RunarBuildTests(unittest.TestCase):
    def test_build_uses_only_the_selected_commit_and_packaged_overlay(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            checkout = root / "checkout"
            checkout.mkdir()

            def git(*args):
                return subprocess.check_output([
                    "git", "-c", "init.templateDir=", "-c", "core.hooksPath=/dev/null",
                    "-c", "user.name=Test", "-c", "user.email=test@example.org", *args,
                ], cwd=checkout, text=True).strip()

            git("init", "-q")
            contents = {name: "package fixture\n" for name in verifier_backend.RUNAR_FILES}
            contents.update({"go.work": "go 1.26\n", "compilers/go/go.mod": "module example.org/fixture\n",
                             ".gitignore": "local-ignore.txt\n"})
            for name, content in contents.items():
                path = checkout / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
            git("add", ".")
            git("commit", "-q", "--no-gpg-sign", "-m", "Pinned input fixture")
            revision = git("rev-parse", "HEAD")

            # Local editor state is not a build input.
            (checkout / "go.work").write_text("working tree edit\n")
            (checkout / "compilers/go/local-ignore.txt").write_text("ignored note\n")
            (checkout / "compilers/go/local-note.txt").write_text("untracked note\n")

            original_checked = verifier_backend.checked
            calls = []

            def checked(command, **kwargs):
                if command[:2] == ["git", "apply"]:
                    # These small fixture files stand in for the pinned upstream sources.
                    return ""
                if command[0] != "fixture-go":
                    return original_checked(command, **kwargs)
                calls.append(command)
                cwd = kwargs["cwd"]
                snapshot = cwd.parent.parent
                self.assertNotEqual(snapshot, checkout)
                self.assertEqual(kwargs["env"]["GOWORK"], str(snapshot / "go.work"))
                self.assertEqual(kwargs["env"]["GOENV"], "off")
                self.assertEqual(kwargs["env"]["GOFLAGS"], "")
                self.assertEqual((snapshot / "go.work").read_text(), contents["go.work"])
                self.assertEqual((cwd / "go.mod").read_text(), contents["compilers/go/go.mod"])
                self.assertFalse((cwd / "local-note.txt").exists())
                self.assertFalse((cwd / "local-ignore.txt").exists())
                overlay = json.loads(Path(command[command.index("-overlay") + 1]).read_text())["Replace"]
                self.assertEqual(set(map(Path, overlay)), {
                    *(snapshot / name for name in verifier_backend.RUNAR_FILES),
                    *(cwd / "codegen" / name for name in verifier_backend.RUNAR_EXTENSION_FILES),
                })
                self.assertTrue(all(Path(p).is_file() for p in overlay.values()))
                for name in verifier_backend.RUNAR_FILES:
                    self.assertEqual(Path(overlay[str(snapshot / name)]).read_text(), contents[name])
                return ""

            with (patch.object(verifier_backend, "checked", side_effect=checked),
                  patch.dict("os.environ", {"GOFLAGS": "-v"})):
                with patch.object(verifier_backend, "RUNAR_REVISION", "0" * 40):
                    with self.assertRaisesRegex(ValueError, "expected a Rúnar checkout"):
                        verifier_backend.build_adapter(checkout, root / "adapter", go="fixture-go")
                self.assertFalse(calls)
                with patch.object(verifier_backend, "RUNAR_REVISION", revision):
                    verifier_backend.build_adapter(checkout, root / "adapter", go="fixture-go")

            self.assertEqual(len(calls), 1)
            self.assertEqual((checkout / "go.work").read_text(), "working tree edit\n")
