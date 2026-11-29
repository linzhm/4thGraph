"""Check the actual native CPN executable, when supplied by a binary build."""
import importlib.util
import inspect
import os
from pathlib import Path
import subprocess
import unittest

from fourthgraph.workflow.cpn_cli import _FORTH_CPN_COMMANDS, _forth_command


BINARY = os.environ.get("FOURTHGRAPH_NATIVE_BIN")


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


if __name__ == "__main__":
    unittest.main()
