"""Run the application fixtures through a separately pinned 4thGraph CLI."""

import argparse
from copy import deepcopy
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
import lzma
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
CONTRACTS = ROOT.parent / "contracts"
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
            and {"mint-b", "split-b", "pre-merge-b", "merge", "transfer", "partial-burn", "full-burn"} <= unreachable
            and "mint-a" not in unreachable, "missing issuance right must block its branch and successors")
    missing_transfer = json.loads(model.read_bytes())
    missing_transfer["transitions"] = [row for row in missing_transfer["transitions"] if row["name"] != "pre-merge-b"]
    control = write_json(output / "missing-pre-merge.input.json", missing_transfer)
    report = cli_report(toolchain, output, "missing-pre-merge", "cpn", "check-model", control)
    require(report["ok"] and report["analysis"]["complete"] and "merge" in report["analysis"]["never_enabled"],
            "a split without the independent transfer must leave the merge disabled")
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


EVIDENCE_DRAFTS = {
    "chain_evidence": ("73e58f6aaa9f1f614b933f72cca1a8ffc4db33de", "replay"),
    "detached_receipt": ("b091dbe4bcd8fc006ce59dd3bcb42e68a25d8119", "verification"),
}


def load_evidence_draft(checkout, module):
    revision, package = EVIDENCE_DRAFTS[module]
    cwd = str(checkout.resolve())
    head = subprocess.check_output(["git", "-C", cwd, "rev-parse", "HEAD"], text=True).strip()
    changes = subprocess.check_output(["git", "-C", cwd, "status", "--porcelain"], text=True)
    require(head == revision and not changes, f"use a clean {module} checkout at {revision}")
    name = f"fourthgraph.{package}.{module}"
    path = checkout / "src" / "fourthgraph" / package / f"{module}.py"
    spec = spec_from_file_location(name, path)
    result = module_from_spec(spec)
    sys.modules[name] = result
    spec.loader.exec_module(result)
    return result


def replay_demo_profile(toolchain, output, chain_toolchain, proof_toolchain, isolated_regtest, *,
                        proof_view=None, token_lock_candidate=False, token_lock_successors=False):
    profile = json.loads((ROOT / "lifecycle-profile.json").read_bytes())
    sys.path.insert(0, str(toolchain / "src"))
    try:
        from lifecycle_profile import assemble, check_declarations

        if proof_view:
            from proof_view_fixture import check_proof_view

            receipt = check_proof_view(*proof_view, policy=profile["policy"])
            receipt["fixture_sha256"] = sha256((ROOT / "proof_view_fixture.py").read_bytes()).hexdigest()
            write_json(output / "proof-view.json", receipt)

        if token_lock_candidate:
            from token_lock_fixture import check_token_lock

        if token_lock_successors:
            from token_successors_fixture import check_token_successors

        evidence = regtest = None
        if isolated_regtest:
            from regtest_fixture import Regtest

            regtest = Regtest()
        if chain_toolchain:
            from wallet_fixture import FixtureEvidence

            chain = load_evidence_draft(chain_toolchain, "chain_evidence")
            detached = load_evidence_draft(proof_toolchain, "detached_receipt")
            evidence = FixtureEvidence(output, chain, detached, regtest)
    finally:
        sys.path.pop(0)

    model = json.loads((ROOT / "lifecycle.cpn.json").read_bytes())
    cases = json.loads((ROOT / "cases.json").read_bytes())
    check_declarations(profile, model, cases)

    def replay(name, tx, parents, height, *, rejected=False):
        request = {
            "schema": "4thgraph.spend-request/1", "transaction_hex": tx.serialize().hex(),
            "parents": list(dict.fromkeys(parent.serialize().hex() for parent, _, _ in parents)),
            "utxo_heights": [parent_height for _, _, parent_height in parents],
            "spend_height": height, "activation_height": ACTIVATION_HEIGHT,
        }
        path = write_json(output / f"demo-{name}.input.json", request)
        result = cli_report(toolchain, output, f"demo-{name}", "validate-spend", path, exit_code=3 if rejected else 0)
        require(result["status"] == ("rejected" if rejected else "accepted") and result["txid"] == tx.txid(),
                f"{name}: unexpected demo authorization verdict")
        return f"demo-{name}.json"

    def build_lock(name, source, entry, bindings):
        parameters = [arg for key, value in bindings.items() for arg in ("--bind-bytes", f"{key}={value.hex()}")]
        return cli_report(toolchain, output, name, "build", CONTRACTS / source, "--kind", "script-builder",
                          "--entry", entry, *parameters)

    result = assemble(profile, replay, evidence, regtest)
    require(result["remaining"] == {"split-a-change": 12, "split-b-change": 13, "merge-change": 5, "r1-change": 1},
            "demo replay must leave the four expected token outputs")
    require([row["outpoint"] for row in result["main"]["merge"]["vin"][:2]]
            == [result["main"][name]["vout"][0]["outpoint"] for name in ("pre-merge-a", "pre-merge-b")],
            "merge must consume both actual transfer results in order")
    result["scope"] = ("isolated regtest, input authorization Script and application accounting" if regtest else
                       "synthetic transactions, input authorization Script and application accounting")
    if proof_view:
        result["proof_view_experiment"] = {"report": "proof-view.json", "status": receipt["status"],
                                           "scope": receipt["scope"]}
    if token_lock_candidate:
        def compile_lock(bindings):
            return build_lock("token-lock-build", "token-lock-candidate.fth", "candidate-token-lock", bindings)

        reference = json.loads((output / "demo-transfer.input.json").read_bytes())
        lock_evidence = check_token_lock(profile, reference, compile_lock, replay)
        lock_evidence["fixture_sha256"] = sha256((ROOT / "token_lock_fixture.py").read_bytes()).hexdigest()
        write_json(output / "token-lock-candidate.json", lock_evidence)
        result["token_lock_candidate"] = {"report": "token-lock-candidate.json",
                                          "status": lock_evidence["status"], "scope": lock_evidence["scope"]}
    if token_lock_successors:
        def compile_code(name, identity):
            return build_lock(name, "token-successors.fth", "continuing-token-code", {"policy-digest": identity})

        successor_evidence = check_token_successors(profile["policy"], compile_code, replay)
        successor_evidence["fixture_sha256"] = sha256((ROOT / "token_successors_fixture.py").read_bytes()).hexdigest()
        write_json(output / "token-lock-successors.json", successor_evidence)
        result["token_lock_successors"] = {"report": "token-lock-successors.json", "status": successor_evidence["status"],
                                           "scope": successor_evidence["scope"]}
    write_json(output / "demo-profile.json", result)
    write_human_summary(output, result)
    summary = {"policy_sha256": result["policy_sha256"], "scope": result["scope"],
               "path": "demo-profile.json", "outstanding_units": result["outstanding_units"],
               "proof": result["proof"]["status"], "node": result["node"]}
    if proof_view:
        summary["proof_view_experiment"] = result["proof_view_experiment"]
    if token_lock_candidate:
        summary["token_lock_candidate"] = result["token_lock_candidate"]
    if token_lock_successors:
        summary["token_lock_successors"] = result["token_lock_successors"]
    return summary


def write_human_summary(output, profile):
    measured = profile["bundle_measurement"]
    lines = [
        "# SPV Token Demo-70 acceptance", "",
        f"Policy SHA-256 `{profile['policy_sha256']}`.", "",
        f"Minted 70 units and burned 39. Outstanding supply is {profile['outstanding_units']} units.",
        f"The signed lifecycle totals {measured['bytes']} wire bytes and {measured['input_script_bytes']} input Script bytes.",
        "", "| Stage | Transaction ID | Input Script |", "| --- | --- | --- |",
        *(f"| {stage} | `{profile['main'][stage]['txid']}` | {profile['main'][stage]['script']} |"
          for stage in profile["stage_order"]),
        "", "See `demo-profile.json` for the exact input and output slots, policy, proof status and evidence.",
        "Fresh proof and proof-backed recipient acceptance are pending.",
    ]
    if profile["chain_view"]:
        lines.append(f"R1 and R2 used separate fixture stores. Chain scope is {profile['chain_view']['scope']}.")
    if profile["bootstrap_admission"]:
        lines.append("The isolated BSV node admitted and mined every main fixture transaction.")
    if "proof_view_experiment" in profile:
        lines.extend(["", "The optional inert proof-view check passed. See `proof-view.json` for the unchanged "
                      "ForkID ALL view, changed wire identities, and input and output controls. "
                      "The evidence covers host ABI and serialization. Token Script authentication remains pending."])
    if "token_lock_candidate" in profile:
        lines.extend(["", "The optional fixed candidate lock passed independent Script replay. See "
                      "`token-lock-candidate.json` for exact prevouts, profiles, output commitments "
                      "and rejection controls. The experiment uses a separate synthetic parent."])
    if "token_lock_successors" in profile:
        lines.extend(["", "The separate continuing-lock candidate passed Script replay for a payment and for "
                      "both re-spends of its actual outputs. See `token-lock-successors.json` for the "
                      "same-policy Script code, exact outpoints and rejection controls."])
    (output / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run(toolchain, output, chain_toolchain=None, proof_toolchain=None, isolated_regtest=False, *,
        proof_view=None, token_lock_candidate=False, token_lock_successors=False):
    def git(*arguments):
        return subprocess.check_output(["git", "-C", str(toolchain), *arguments], text=True).strip()

    require(git("rev-parse", "HEAD") == TOOLCHAIN and not git("status", "--porcelain"),
            f"use a clean 4thGraph checkout at {TOOLCHAIN}")
    require((chain_toolchain is None) == (proof_toolchain is None),
            "provide both --chain-toolchain and --proof-toolchain for fixture wallet evidence")
    require(not isolated_regtest or chain_toolchain is not None,
            "--isolated-regtest requires both chain and proof adapter checkouts")
    archive_bytes = ARCHIVE.read_bytes()
    require(sha256(archive_bytes).hexdigest() == ARCHIVE_SHA256, "unexpected archived payment packet digest")
    output.mkdir()
    sources = ("lifecycle.cpn.json", "lifecycle-profile.json", "conservation.json", "conservation.fth", "cases.json",
               "lifecycle_profile.py", "wallet_fixture.py", "regtest_fixture.py", "run.py")
    result = {
        "schema": "4thgraph.spv-token.acceptance/1",
        "scope": "model, local Forth, synthetic authorization Script and archived Script",
        "toolchain_revision": TOOLCHAIN,
        "fixture_evidence_revisions": {name: spec[0] for name, spec in EVIDENCE_DRAFTS.items()}
        if chain_toolchain else None,
        "archive_sha256": ARCHIVE_SHA256,
        "fixture_sha256": {name: sha256((ROOT / name).read_bytes()).hexdigest() for name in sources},
        "model": check_model(toolchain, output),
        "conservation": check_conservation(toolchain, output),
        "demo_profile": replay_demo_profile(toolchain, output, chain_toolchain, proof_toolchain, isolated_regtest,
                                            proof_view=proof_view, token_lock_candidate=token_lock_candidate,
                                            token_lock_successors=token_lock_successors),
        "archived_path": check_archived_path(toolchain, output),
        "archived_actions": replay_archived_actions(toolchain, output, archive_bytes),
        "application_release": "pending",
        "pending": {
            "same-policy enforcing token locks and verifier inputs": [193, 206, 230],
            "detached proof verification and renewal": [215, 228],
            "proof-backed recipient acceptance": [216, 228, 229],
            "composed Token WASM assembly": [205],
            "proof-equipped bundle measurements": [206, 208, 228],
        },
    }
    write_json(output / "summary.json", result)
    return result


def run_fresh_demo70(args):
    project = ROOT.parent
    repo = ROOT.parents[2]
    proof_dir = project / "proofs"
    output = args.output.resolve()
    output.mkdir()
    evidence = output / "evidence"
    subprocess.run([
        "bash", str(repo / "shared/verify_node.sh"), "--profile", "managed-demo", "--",
        sys.executable, str(proof_dir / "build_demo70_continuing_proof.py"),
        "--dual-issuance", "--include-merge", "--full-lifecycle", "--regtest", "--output", str(evidence),
        "--toolchain", str(args.toolchain.resolve()), "--circom", str(args.circom.resolve()),
        "--snarkjs", str(args.snarkjs.resolve()), "--ptau", str(args.ptau.resolve()), "--ptau-sha256", args.ptau_sha256,
    ], cwd=repo, check=True, stdout=sys.stderr)
    wallet_run = subprocess.run([
        sys.executable, str(proof_dir / "replay_demo70_dual_wallet.py"),
        "--cli", str(args.spv_token_cli.resolve()), "--evidence", str(evidence),
    ], cwd=output, check=True, stdout=subprocess.PIPE, text=True)
    wallet = json.loads(wallet_run.stdout)
    wallet_report = write_json(output / "wallet.json", wallet)
    proof_report = evidence / "continuing-proof-report.json"
    proof = json.loads(proof_report.read_bytes())
    require(wallet["lifecycle"]["outstanding_units"] == proof["burn"]["outstanding_units"] == 31,
            "independent wallets did not reconcile the expected final supply")
    node_tx = proof["node"]["transactions"]
    result = {"schema": "4thgraph.spv-token.fresh-lifecycle/1", "scope": "isolated-regtest-confirmed",
              "profile": proof["profile"]["id"], "profile_sha256": proof["profile_sha256"],
              "proof_report": str(proof_report.relative_to(output)), "wallet_report": wallet_report.name,
              "application_release": "pending", "pending": {"compact_receipt_renewal": 228},
              "issued_units": proof["burn"]["issued_units"], "burned_units": proof["burn"]["burned_units"],
              "outstanding_units": proof["burn"]["outstanding_units"],
              "transactions": {name: node_tx[name] for name in proof["ordered_transactions"]},
              "bundle": {"settlement_bytes": sum(node_tx[name]["bytes"] for name in proof["ordered_transactions"]),
                         "including_funding_bytes": sum(row["bytes"] for row in node_tx.values()),
                         "including_funding_fees_satoshis": sum(row["fee_satoshis"] for row in node_tx.values())}}
    write_json(output / "summary.json", result)
    lines = ["# Demo-70 fresh regtest lifecycle", "", f"Profile `{result['profile']}` and digest `{result['profile_sha256']}`.",
             "", "Issued 70 units and burned 39. Four independently verified outputs retain 31 units.",
             "", "| Stage | Transaction ID | Height | Wire bytes |", "| --- | --- | ---: | ---: |",
             *(f"| {name} | `{row['txid']}` | {row['height']} | {row['bytes']} |"
               for name, row in result["transactions"].items()),
             "", "See `wallet.json` for independently verified receipts, inclusion and adopted-tip observations.",
             "Compact receipt renewal remains tracked in #228."]
    (output / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--toolchain", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path, help="new directory for native 4thGraph receipts")
    parser.add_argument("--require-demo", action="store_true",
                        help="exit nonzero while mandatory fresh lifecycle gates remain open")
    parser.add_argument("--chain-toolchain", type=Path, help="pinned #225 checkout")
    parser.add_argument("--proof-toolchain", type=Path, help="pinned #226 checkout")
    parser.add_argument("--isolated-regtest", action="store_true",
                        help="admit the fixture through the existing peerless regtest launcher")
    parser.add_argument("--proof-view-package", type=Path, help="four-input test-only ABI v1 manifest for the inert probe")
    parser.add_argument("--proof-view-package-sha256", help="independently pinned digest of the test manifest")
    parser.add_argument("--token-lock-candidate", action="store_true",
                        help="replay the separate fixed transfer candidate lock through native Script")
    parser.add_argument("--token-lock-successors", action="store_true",
                        help="replay both actual successor outputs of the separate continuing lock through native Script")
    parser.add_argument("--fresh-demo70", action="store_true", help="mine and independently replay the fresh Demo-70 lifecycle")
    for flag in ("circom", "snarkjs", "ptau", "spv-token-cli"):
        parser.add_argument(f"--{flag}", type=Path)
    parser.add_argument("--ptau-sha256")
    args = parser.parse_args()
    if (args.proof_view_package is None) != (args.proof_view_package_sha256 is None):
        parser.error("--proof-view-package and --proof-view-package-sha256 must be supplied together")
    proof_view = (args.proof_view_package.resolve(), args.proof_view_package_sha256) if args.proof_view_package else None
    if args.fresh_demo70:
        if not all((args.circom, args.snarkjs, args.ptau, args.ptau_sha256, args.spv_token_cli)):
            parser.error("--fresh-demo70 requires --circom, --snarkjs, --ptau, --ptau-sha256 and --spv-token-cli")
        if any((args.chain_toolchain, args.proof_toolchain, args.isolated_regtest, proof_view, args.token_lock_candidate,
                args.token_lock_successors)):
            parser.error("the fresh lifecycle uses its own node and proof fixtures")
    try:
        if args.fresh_demo70:
            result = run_fresh_demo70(args)
        else:
            result = run(args.toolchain.resolve(), args.output.resolve(), args.chain_toolchain,
                         args.proof_toolchain, args.isolated_regtest, proof_view=proof_view,
                         token_lock_candidate=args.token_lock_candidate, token_lock_successors=args.token_lock_successors)
    except (ImportError, KeyError, OSError, subprocess.CalledProcessError, ValueError) as error:
        parser.exit(1, f"acceptance replay failed: {error}\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    if args.require_demo and result["application_release"] != "accepted":
        parser.exit(2, f"mandatory lifecycle gates pending; see {args.output / 'summary.json'}\n")


if __name__ == "__main__":
    main()
