"""Check the four alternative resource paths with the pinned #161 4thGraph CLI."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys


CPN_REVISION = "70f21f4befcde667fc03d4cc3391b32df6defda3"
MODEL = Path(__file__).resolve().with_name("cuts.cpn.json")
LAB = MODEL.parent.parent
ROUTES = ("raw", "and", "companion", "recursive")


def run(args):
    checkout = args.checkout.resolve()
    git = subprocess.check_output(["git", "-C", checkout, "rev-parse", "HEAD"], text=True).strip()
    if git != CPN_REVISION:
        raise ValueError(f"CPN checkout must be {CPN_REVISION}, got {git}")
    env = {**os.environ, "PYTHONPATH": str(checkout / "src")}
    cli = [sys.executable, "-m", "fourthgraph.workflow.protocol"]

    def invoke(*params):
        return json.loads(subprocess.check_output([*cli, *params], env=env, cwd=checkout))

    check = invoke("cpn", "check-model", MODEL)
    inventory = invoke("cpn", "inspect-evidence", MODEL)
    a = check["analysis"]
    if not check["ok"] or not a["complete"] or a["never_enabled"] or inventory["diagnostics"]:
        raise ValueError("CPN analysis or evidence inventory failed")
    terminals = [{k for k, count in a["states"][idx]["marking"].items() if count}
                 for idx in a["deadlocks"]]
    expected = [{r + suffix for suffix in ("-1", "-25", "-44", "-next-evidence")}
                for r in ROUTES]
    if len(terminals) != len(expected) or any(t not in terminals for t in expected):
        raise ValueError("unexpected CPN terminal markings")
    statements = {}
    for entry in inventory["transitions"]:
        if not entry["word"]:
            continue
        source = LAB / entry["forth_source"]
        fingerprint = sha256(source.read_bytes()).hexdigest()
        words = [entry["word"]] + [row["check_word"] for row in entry["constraints"]
                                  if isinstance(row, dict) and "check_word" in row]
        for word in words:
            if (word, fingerprint) in statements:
                continue
            artifact = invoke(source, "--entry", word, "--optimize", "stack")
            script = bytes.fromhex(artifact["script_hex"])
            statements[word, fingerprint] = {
                "source_sha256": fingerprint, "script_bytes": len(script),
                "script_sha256": sha256(script).hexdigest(),
            }

    print(json.dumps({
        "cpn_tool_revision": git, "model_sha256": sha256(MODEL.read_bytes()).hexdigest(),
        "abstraction": a["abstraction"], "states": len(a["states"]), "edges": len(a["edges"]),
        "transitions": len(inventory["transitions"]), "terminal_routes": ROUTES,
        "evidence_scope": inventory["scope"], "unverified": inventory["not_checked"],
        "compiled_policy_fragments": {word: result for (word, _), result in statements.items()},
    }, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path, help="4thGraph checkout at the pinned CPN revision")
    run(parser.parse_args())
