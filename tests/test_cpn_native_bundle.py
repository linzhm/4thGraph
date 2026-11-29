"""Check the actual native CPN executable, when supplied by a binary build."""
import importlib.util
import inspect
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import shutil
import unittest

from fourthgraph.workflow.cpn_cli import _FORTH_CPN_COMMANDS, _forth_command


BINARY = os.environ.get("FOURTHGRAPH_NATIVE_BIN")
GFORTH = os.environ.get("FOURTHGRAPH_GFORTH") or shutil.which("gforth")
ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(importlib.util.find_spec("tx_engine"), "requires the pinned chain-gang Python binding")
class CPNRegistryTests(unittest.TestCase):
    def test_every_registered_command_resolves_to_an_argv_entry(self):
        for command, (module, name) in _FORTH_CPN_COMMANDS.items():
            with self.subTest(command=command):
                entry = _forth_command(module, name)
                self.assertTrue(callable(entry))
                inspect.signature(entry).bind([])


@unittest.skipUnless(BINARY, "set FOURTHGRAPH_NATIVE_BIN to the built 4thgraph executable")
class NativeCPNCommandTests(unittest.TestCase):
    def test_all_forth_cpn_commands_are_packaged(self):
        # Each command resolves its own dependencies before argparse prints help;
        # this catches modules omitted by static binary packaging.
        for command in _FORTH_CPN_COMMANDS:
            with self.subTest(command=command):
                result = subprocess.run(
                    [BINARY, "cpn", command, "--help"], cwd=Path(BINARY).resolve().parent,
                    capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("usage:", result.stdout.lower())


    @unittest.skipUnless(GFORTH, "set FOURTHGRAPH_GFORTH to an installed Gforth executable")
    def test_native_linear_solver_executes_the_wasm_checker(self):
        # Run from outside the checkout, with only the built executable and an
        # explicit sample input. The result depends on the packaged native WASM
        # library and metadata as well as the bundled Forth solver.
        with TemporaryDirectory(prefix="4thgraph-native-cpn-") as temporary:
            folder = Path(temporary)
            example = folder / "joint-linear"
            shutil.copytree(ROOT / "projects/workflow-examples/joint-linear", example)
            result = subprocess.run(
                [BINARY, "cpn", "solve-linear", str(example / "two.json"),
                 "--expected-model-sha256", "59ab19e944273d6bbb711349e7157cc822c3e44a793355c14130a940af568b2b",
                 "--gforth", GFORTH], cwd=folder, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
            report = json.loads(result.stdout)
            self.assertEqual(report["status"], "solution_verified")
            self.assertEqual(report["verification"]["completeness_check"]["checker"]["backend"], "wasmtime")


if __name__ == "__main__":
    unittest.main()
