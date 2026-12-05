"""Run the application fixtures through a separately pinned 4thGraph CLI."""

import argparse
from copy import deepcopy
from hashlib import sha256
import json
import lzma
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
TOOLCHAIN = "a83f59c8a2a5c23fd30b1bb9def1e87dd51d92b3"
PATH_SPEC = "8cd36a1eeef97476ecb3c5fa46f1fa718a0a3f8d82f6557053c81b6bf4d16b16"
ARCHIVE = ROOT.parent / "fixtures/two-slot-lifecycle-regtest/packets.json.xz"
ARCHIVE_SHA256 = "23cc1864a2e46a2fcbe0729bccc235016e898c96596b4f83b4c39c39eca06c94"
ACTIVATION_HEIGHT = 2
ARCHIVE_ACTIONS = (
    "mint-300", "mint-200", "mint-150", "alice-to-bob", "bob-to-carol",
    "freeze-carol", "unfreeze-carol", "partial-burn", "full-burn",
)
REMAINDER = {"split-a-change", "split-b-change", "merge-change", "r1-change"}


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def require(condition, message):
    if not condition:
        raise ValueError(message)


def cli_report(toolchain, output, name, *arguments, exit_code=0):
    command = [sys.executable, "-m", "fourthgraph.cli", *map(str, arguments)]
    env = dict(os.environ, PYTHONPATH=str(toolchain / "src"), PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run(command, cwd=toolchain, env=env, text=True, capture_output=True)
    path = output / f"{name}.json"
    path.write_text(result.stdout, encoding="utf-8")
    if result.stderr:
        (output / f"{name}.stderr").write_text(result.stderr, encoding="utf-8")
    require(result.returncode == exit_code,
            f"{name}: expected 4thGraph exit {exit_code}, got {result.returncode}; see {path}")
    return json.loads(result.stdout)


def check_model(toolchain, output):
    model = ROOT / "lifecycle.cpn.json"
    report = cli_report(toolchain, output, "model", "cpn", "check-model", model)
    analysis = report["analysis"]
    require(report["ok"] and analysis["complete"] and not analysis["never_enabled"],
            "expected complete exploration with every lifecycle transition reachable")
    require(len(analysis["deadlocks"]) == 1, "expected one terminal marking")
    terminal = analysis["states"][analysis["deadlocks"][0]]["marking"]
    require({name for name, count in terminal.items() if count} == REMAINDER,
            "unexpected terminal UTXO references")
    evidence = cli_report(toolchain, output, "inventory", "cpn", "inspect-evidence", model)
    require(evidence["scope"] == "logical-declarations-only" and not evidence["diagnostics"],
            "expected a structurally valid evidence inventory")

    missing_right = json.loads(model.read_bytes())
    genesis = next(row for row in missing_right["transitions"] if row["name"] == "genesis")
    genesis["outputs"] = [port for port in genesis["outputs"] if port["name"] != "mint-right-b"]
    control = write_json(output / "missing-right.input.json", missing_right)
    report = cli_report(toolchain, output, "missing-right", "cpn", "check-model", control)
    unreachable = set(report["analysis"]["never_enabled"])
    require(report["ok"] and report["analysis"]["complete"]
            and {"mint-b", "split-b", "move-b", "merge", "transfer", "partial-burn", "full-burn"} <= unreachable
            and "mint-a" not in unreachable, "missing issuance right must block its branch and successors")
    return {"scope": evidence["scope"], "states": len(analysis["states"]), "edges": len(analysis["edges"])}


def check_conservation(toolchain, output):
    spec = ROOT / "conservation.json"
    cases = json.loads((ROOT / "cases.json").read_bytes())
    outcomes = {}
    for case in cases:
        name, residual = case["id"], case["residual"]
        candidate = write_json(output / f"balance-{name}.input.json", {"values": case["values"]})
        report = cli_report(toolchain, output, f"balance-{name}", "cpn", "evaluate-formulas",
                            spec, candidate, exit_code=int(residual != 0))
        expected = "rejected" if residual else "accepted"
        row, = report["results"]
        require(report["status"] == expected and row["forth_compiled_script_executed"]
                and row["residual"] == residual and row["accepted"] == (residual == 0),
                f"{name}: unexpected Forth conservation result")
        outcomes[name] = expected
    chain = cli_report(toolchain, output, "balance-chain-target", "cpn", "evaluate-formulas",
                       spec, "--compile-assertions", "--target", "chain", exit_code=2)
    require(chain["status"] == "unsupported" and chain["assertion_mapping"]["artifact"] is None,
            "expected an explicit unsupported chain target")
    return {"scope": "local Forth predicate", "cases": outcomes, "chain_target": chain["status"]}


def check_archived_path(toolchain, output):
    example = toolchain / "projects/workflow-examples/spv-path"
    spec, candidate = example / "spec.json", example / "candidate.json"
    report = cli_report(toolchain, output, "archived-path", "cpn", "verify-path", spec, candidate,
                        "--spec-sha256", PATH_SPEC, "--archive", ARCHIVE)
    require(report["status"] == "partial" and not report["verified"]
            and report["path"]["reached"] and report["script"]["status"] == "passed"
            and [row["inputs"] for row in report["script"]["transitions"]] == [4, 4],
            "expected two complete archived Script checks with partial overall scope")

    candidate_value = json.loads(candidate.read_bytes())
    missing = deepcopy(candidate_value)
    del missing["steps"][1]["openings"]["opening_a"]
    controls = {"missing-opening": (missing, "each evidence port must be supplied exactly once")}
    wrong = deepcopy(candidate_value)
    openings = wrong["steps"][1]["openings"]
    openings["opening_a"]["outpoint"] = openings["opening_b"]["outpoint"]
    controls["wrong-outpoint"] = (wrong, "evidence binding mismatch for t2:opening_a")
    for name, (value, reason) in controls.items():
        path = write_json(output / f"{name}.input.json", value)
        result = cli_report(toolchain, output, name, "cpn", "verify-path", spec, path,
                            "--spec-sha256", PATH_SPEC, "--mode", "simulate", exit_code=1)
        require(result["status"] == "rejected" and result["reason"] == reason,
                f"{name}: expected rejection of the supplied evidence reference")
    return {"status": report["status"], "script": report["script"]["status"],
            "reference_controls": list(controls), "unchecked": report["not_checked"]}


def replay_archived_actions(toolchain, output, archive_bytes):
    # Use the pinned toolchain's wire parser to adapt parent heights to vin order.
    # Multiple inputs can refer to different outputs of the same parent.
    sys.path.insert(0, str(toolchain / "src"))
    try:
        from fourthgraph.bsv.transaction import Transaction
    finally:
        sys.path.pop(0)

    actions = json.loads(lzma.decompress(archive_bytes))["actions"]
    require(set(actions) == set(ARCHIVE_ACTIONS), "unexpected archived action set")
    outcomes = {}
    for name in ARCHIVE_ACTIONS:
        packet = actions[name]
        payment = packet["payment"]
        transaction = Transaction.parse(bytes.fromhex(payment["raw"]))
        heights = {Transaction.parse(bytes.fromhex(row["raw"])).txid_wire(): row["height"]
                   for row in packet["parents"]}
        request = {
            "schema": "4thgraph.spend-request/1", "transaction_hex": payment["raw"],
            "parents": [row["raw"] for row in packet["parents"]],
            "utxo_heights": [heights[txin.txid] for txin in transaction.inputs],
            "spend_height": payment["height"], "activation_height": ACTIVATION_HEIGHT,
        }
        path = write_json(output / f"spend-{name}.input.json", request)
        report = cli_report(toolchain, output, f"spend-{name}", "validate-spend", path)
        require(report["status"] == "accepted" and report["txid"] == transaction.txid(),
                f"{name}: expected archived input Script acceptance")
        outcomes[name] = report["txid"]
    return outcomes


def check_local_fixture(toolchain, output):
    from lifecycle import run_fixture, spend_request

    def replay(name, tx, inputs, height):
        receipt = f"fixture-{name}"
        request = write_json(output / f"{receipt}.input.json",
                             spend_request(tx, inputs, height, ACTIVATION_HEIGHT))
        report = cli_report(toolchain, output, receipt, "validate-spend", request)
        require(report["status"] == "accepted" and report["txid"] == tx.txid(),
                f"{name}: offline input Script replay failed")
        return {"status": "accepted", "scope": report["scope"], "receipt": f"{receipt}.json"}

    def replay_balance(name, values):
        receipt = f"fixture-balance-{name}"
        request = write_json(output / f"{receipt}.input.json", {"values": values})
        report = cli_report(toolchain, output, receipt, "cpn", "evaluate-formulas",
                            ROOT / "conservation.json", request)
        row, = report["results"]
        require(row["accepted"] and row["forth_compiled_script_executed"],
                f"{name}: local Forth accounting rejected bound slots")

    return run_fixture(replay, replay_balance)


def write_summary(output, result):
    fixture = result["local_fixture"]
    supply = fixture["supply"]
    lines = [
        "# SPV Token acceptance", "",
        f"Policy `{fixture['policy_id']}` on fixture asset `{fixture['asset_id']}`.", "",
        f"Minted {supply['minted']}, burned {supply['burned']}, remaining {supply['remaining']} units.",
        "Both independently authorized pre-merge transfers contribute their actual output.",
        "Each new transaction passed independent offline input Script replay at supplied heights.", "",
        "| Stage | Transaction ID | Script |",
        "| --- | --- | --- |",
        *(f"| {row['stage']} | `{row['txid']}` | {row['script']['status']} |"
          for row in fixture["transactions"]), "",
        "See `summary.json` and the native requests for exact input and output slots.",
        "Fresh proof, chain evidence, recipient acceptance and node admission are pending.",
    ]
    (output / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run(toolchain, output):
    def git(*arguments):
        return subprocess.check_output(["git", "-C", str(toolchain), *arguments], text=True).strip()

    require(git("rev-parse", "HEAD") == TOOLCHAIN and not git("status", "--porcelain"),
            f"use a clean 4thGraph checkout at {TOOLCHAIN}")
    archive_bytes = ARCHIVE.read_bytes()
    require(sha256(archive_bytes).hexdigest() == ARCHIVE_SHA256, "unexpected archived payment packet digest")
    output.mkdir()
    sources = ("lifecycle.cpn.json", "conservation.json", "conservation.fth", "cases.json",
               "profile.json", "lifecycle.py", "run.py")
    sys.path.insert(0, str(toolchain / "src"))
    try:
        local_fixture = check_local_fixture(toolchain, output)
    finally:
        sys.path.pop(0)
    result = {
        "schema": "4thgraph.spv-token.acceptance/1",
        "scope": "local fixture transactions and Forth, model and archived Script",
        "local_fixture": local_fixture,
        "toolchain_revision": TOOLCHAIN,
        "archive_sha256": ARCHIVE_SHA256,
        "fixture_sha256": {name: sha256((ROOT / name).read_bytes()).hexdigest() for name in sources},
        "model": check_model(toolchain, output),
        "conservation": check_conservation(toolchain, output),
        "archived_path": check_archived_path(toolchain, output),
        "archived_actions": replay_archived_actions(toolchain, output, archive_bytes),
        "application_release": "pending",
        "pending": {
            "selected proof-backed Token locking Script": [193, 205, 228],
            "detached proof verification and renewal": [215, 228],
            "independent chain inclusion and current spend status": [216, 229],
            "composed Token WASM assembly": [205],
            "same-shape depth and width measurements": [206, 208],
        },
    }
    write_json(output / "summary.json", result)
    write_summary(output, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--toolchain", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path, help="new directory for native 4thGraph receipts")
    parser.add_argument("--require-demo", action="store_true",
                        help="exit nonzero while mandatory fresh lifecycle gates remain open")
    args = parser.parse_args()
    try:
        result = run(args.toolchain.resolve(), args.output.resolve())
    except (ImportError, KeyError, OSError, subprocess.CalledProcessError, ValueError) as error:
        parser.exit(1, f"acceptance replay failed: {error}\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    if args.require_demo and result["application_release"] != "accepted":
        parser.exit(2, f"mandatory lifecycle gates pending; see {args.output / 'summary.json'}\n")


if __name__ == "__main__":
    main()
