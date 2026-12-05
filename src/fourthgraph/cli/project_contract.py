"""Run the repository's project-contract builder or verifier."""

import argparse
from pathlib import Path
import subprocess
import sys


def main(argv):
    parser = argparse.ArgumentParser(prog="4thgraph project-contract", description=__doc__)
    tools = {"build": "build_project_contract.py", "verify": "verify_project_contract.py"}
    parser.add_argument("action", choices=tools)
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    # Resolve from this checkout, never from the caller's current working directory.
    script = Path(__file__).resolve().parents[3] / "tools" / tools[args.action]
    if not script.is_file() or getattr(sys, "frozen", False):
        parser.error("project-contract requires an editable installation from the 4thGraph checkout")
    return subprocess.run([sys.executable, str(script), *args.arguments], check=False).returncode
