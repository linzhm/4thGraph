"""Replay mined management receipts through two independent standalone wallets."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


CAROL = "021ace543af5a7968fce0bcd5b5f4cd054c0026a0333d879fb248dc82f1c781579"
DAVE = "02a06f6606d26b3a61c0d759145bbf95a1a5ae5c45aaf6cc8707af4ec958ffbbf1"


def read(path):
    return json.loads(path.read_text())


def save(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def require(condition, message):
    if not condition:
        raise ValueError(message)


def run(cli, evidence, out):
    report = read(evidence / "continuing-proof-report.json")
    require(report["chain_inclusion"] == "isolated-regtest-confirmed", "expected the mined regtest fixture")
    profile = report["profile"]
    policy_file = save(out / "policy.json", {
        "schema": "spv-token.demo70-lineage-policy/1", "network": "regtest", "anchor": report["approved_anchor"],
        "state_encoding": profile["state_encoding"], "manager_key": profile["manager_key"],
        "profile_sha256": report["profile_sha256"], "token_code_sha256": report["token_code_sha256"],
        "verifier_lock_sha256": report["verifier_sha256"], "chronicle_activation_height": 2, "profile": profile,
    })
    ordered = report["lineage_replay"]
    requests = {name: evidence / report["cases"][name]["spend_request"] for name in ordered}
    views = {name: evidence / path for name, path in report["wallet_views"].items()}

    def call(*args):
        result = subprocess.run([sys.executable, str(cli), *map(str, args)], capture_output=True, text=True)
        require(result.returncode == 0, result.stderr.strip())
        return json.loads(result.stdout)

    def receive(wallet, name, stage, owner, frozen):
        request = read(requests[stage])
        outpoint = f'{report["cases"][stage]["txid"]}:0'
        expectation = save(out / f"{name}.expect.json", {"outpoint": outpoint, "owner": owner, "units": 18,
                                                        "kind": "token", "frozen": frozen})
        flags = [item for step in ordered[:ordered.index(stage) + 1] for item in ("--spend-request", requests[step])]
        imported = call("wallet", "import", "--db", wallet, "--policy", policy_file, "--expect", expectation, *flags)
        require(imported["wallet_import"] == "added", "expected a new wallet receipt")
        observed = call("wallet", "show", "--db", wallet, "--outpoint", outpoint, "--chain-view", views[name])
        require(observed["inclusion"] == "verified" and observed["included_height"] == request["spend_height"]
                and observed["current_spend"] == "unspent" and observed["frozen"] == frozen,
                f"{name}: wallet did not verify the confirmed output and exact node observation")
        return observed

    carol = out / "carol.sqlite"
    first = receive(carol, "carol-received", "first-payment", CAROL, False)
    frozen = receive(carol, "carol-frozen", "freeze-carol", CAROL, True)
    restored = receive(carol, "carol-restored", "unfreeze-carol", CAROL, False)
    material = read(evidence / report["operator_operations"]["restored-holder-transfer"])
    intent = save(out / "onward.json", {key: material["intent"][key] for key in ("recipient", "verifier")})
    plan = call("wallet", "prepare", "--db", carol, "--outpoint", restored["outpoint"], "--chain-view",
                views["carol-restored"], "--intent", intent)
    require(plan["intent"] == material["intent"], "wallet did not select the exact restored token parent")
    flags = [item for key in ("signatures", "proof", "context")
             for item in (f"--{key}", save(out / f"{key}.json", material[key]))]
    signed = call("assemble", "transfer", "--policy", policy_file, "--intent", save(out / "intent.json", plan["intent"]),
                  *flags)
    wire = read(requests["restored-holder-transfer"])["transaction_hex"]
    require(signed["signed_transaction"] == wire, "wallet did not assemble the exact mined onward spend")
    stale_view = read(views["carol-restored-spent"])
    stale_view["observation"] = read(views["carol-restored"])["observation"]
    stale = call("wallet", "show", "--db", carol, "--outpoint", restored["outpoint"], "--chain-view",
                 save(out / "stale.view.json", stale_view))
    require(stale["inclusion"] == "verified" and stale["observation_scope"] == "different_tip"
            and stale["current_spend"] == "unknown", "wallet reused an unspent observation from the earlier node tip")
    spent = call("wallet", "show", "--db", carol, "--outpoint", restored["outpoint"], "--chain-view",
                 views["carol-restored-spent"])
    require(spent["inclusion"] == "verified" and spent["current_spend"] == "spent", "mined onward spend was not observed")
    dave = receive(out / "dave.sqlite", "dave-payment", "restored-holder-transfer", DAVE, False)
    return {"network": "regtest", "chain_evidence": "mined-peerless-bsv-node",
            "receipts": {"carol_received": first, "carol_frozen": frozen, "carol_restored": restored,
                         "carol_restored_stale": stale, "carol_restored_spent": spent, "dave_received": dave},
            "assembled_txid": signed["txid"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    try:
        with TemporaryDirectory(prefix="spv-managed-regtest-wallets-") as directory:
            result = run(args.cli.resolve(), args.evidence.resolve(), Path(directory))
    except (OSError, KeyError, ValueError) as error:
        parser.exit(1, f"regtest wallet replay failed: {error}\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
