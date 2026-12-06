"""Build and verify project contracts or their per-input unlocking scripts."""

import argparse
from pathlib import Path
import subprocess
import sys

from fourthgraph.cli.io import JsonParser, print_json, read_document


_SCRIPT_SIG_ACTIONS = ("build-script-sig", "verify-script-sig")


def _script_sig(action, argv):
    from fourthgraph.workflow.project_contract import ProjectContract
    from fourthgraph.workflow.script_sig import BUILD_SCHEMA, VERIFICATION_SCHEMA, build_receipt, verify_receipt

    building = action == "build-script-sig"
    schema = BUILD_SCHEMA if building else VERIFICATION_SCHEMA
    replay = build_receipt if building else verify_receipt
    parser = JsonParser(prog=f"4thgraph project-contract {action}")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--approved-sha256", required=True)
    parser.add_argument("--request" if building else "--receipt", dest="document", metavar="FILE|-", required=True)
    try:
        args = parser.parse_args(argv)
        document, _ = read_document(args.document)
        result = replay(ProjectContract(args.manifest, args.approved_sha256), document)
    except (KeyError, TypeError, ValueError, OSError) as error:
        code = getattr(error, "status", "io_error" if isinstance(error, OSError) else "invalid_request")
        print_json({"schema": schema, "status": "failed", "diagnostic": {"code": code, "message": str(error)}})
        return 2
    print_json(result)
    return 0


def main(argv):
    parser = argparse.ArgumentParser(prog="4thgraph project-contract", description=__doc__)
    tools = {"build": "build_project_contract.py", "verify": "verify_project_contract.py"}
    parser.add_argument("action", choices=(*tools, *_SCRIPT_SIG_ACTIONS))
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.action in _SCRIPT_SIG_ACTIONS:
        return _script_sig(args.action, args.arguments)
    # Resolve from this checkout, never from the caller's current working directory.
    script = Path(__file__).resolve().parents[3] / "tools" / tools[args.action]
    if not script.is_file() or getattr(sys, "frozen", False):
        parser.error("project-contract requires an editable installation from the 4thGraph checkout")
    return subprocess.run([sys.executable, str(script), *args.arguments], check=False).returncode
