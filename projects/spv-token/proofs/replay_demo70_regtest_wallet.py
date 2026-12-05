"""Replay mined management receipts through two independent standalone wallets."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


ALICE = "03b97043e785118cf1631581699ff36bf3907467dc5b83f6edb83b1e1aa6495f6b"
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

    def call(*args, error=None):
        result = subprocess.run([sys.executable, str(cli), *map(str, args)], capture_output=True, text=True)
        if error is not None:
            require(result.returncode == 1 and error in result.stderr, f"expected rejection containing {error!r}")
            return None
        require(result.returncode == 0, result.stderr.strip())
        return json.loads(result.stdout)

    def receive(wallet, name, stage, owner, frozen, *, units=18):
        request = read(requests[stage])
        outpoint = f'{report["cases"][stage]["txid"]}:0'
        expectation = save(out / f"{name}.expect.json", {"outpoint": outpoint, "owner": owner, "units": units,
                                                        "kind": "token", "frozen": frozen})
        flags = [item for step in ordered[:ordered.index(stage) + 1] for item in ("--spend-request", requests[step])]
        imported = call("wallet", "import", "--db", wallet, "--policy", policy_file, "--expect", expectation, *flags)
        require(imported["wallet_import"] == "added", "expected a new wallet receipt")
        observed = call("wallet", "show", "--db", wallet, "--outpoint", outpoint, "--chain-view", views[name])
        require(observed["inclusion"] == "verified" and observed["included_height"] == request["spend_height"]
                and observed["current_spend"] == "unspent" and observed["frozen"] == frozen,
                f"{name}: wallet did not verify the confirmed output and exact node observation")
        return observed

    def assemble(name, material, intent):
        flags = [item for key in ("signatures", "proof", "context")
                 for item in (f"--{key}", save(out / f"{name}.{key}.json", material[key]))]
        signed = call("assemble", material["action"], "--policy", policy_file, "--intent", intent, *flags)
        wire = read(requests[name])["transaction_hex"]
        require(signed["signed_transaction"] == wire, f"{name}: wallet did not assemble the exact mined bytes")
        return signed

    def rebuild(name):
        material = read(evidence / report["operator_operations"][name])
        intent = save(out / f"{name}.intent.json", material["intent"])
        call("prepare", material["action"], "--policy", policy_file, "--intent", intent)
        return assemble(name, material, intent)["txid"]

    def verify_selected_output(stage, view, expectation):
        flags = [item for step in ordered[:ordered.index(stage) + 1] for item in ("--spend-request", requests[step])]
        expected = save(out / f"{view}.expect.json", expectation)
        receipt = call("verify-lineage", "--policy", policy_file, "--expect", expected, "--chain-view", views[view], *flags)
        require(receipt["inclusion"] == "verified" and receipt["replay_height_matches_inclusion"],
                f"{view}: wallet did not verify the mined output")
        return receipt

    carol = out / "carol.sqlite"
    rebuilt = {"first-payment": rebuild("first-payment")}
    first = receive(carol, "carol-received", "first-payment", CAROL, False)
    rebuilt["freeze-carol"] = rebuild("freeze-carol")
    frozen = receive(carol, "carol-frozen", "freeze-carol", CAROL, True)
    material = read(evidence / report["operator_operations"]["restored-holder-transfer"])
    intent = save(out / "onward.json", {key: material["intent"][key] for key in ("recipient", "verifier")})
    call("wallet", "prepare", "--db", carol, "--outpoint", frozen["outpoint"], "--chain-view",
         views["carol-frozen"], "--intent", intent, error="a frozen wallet output cannot be transferred")
    rebuilt["unfreeze-carol"] = rebuild("unfreeze-carol")
    restored = receive(carol, "carol-restored", "unfreeze-carol", CAROL, False)
    plan = call("wallet", "prepare", "--db", carol, "--outpoint", restored["outpoint"], "--chain-view",
                views["carol-restored"], "--intent", intent)
    require(plan["intent"] == material["intent"], "wallet did not select the exact restored token parent")
    signed = assemble("restored-holder-transfer", material, save(out / "intent.json", plan["intent"]))
    stale_view = read(views["carol-restored-spent"])
    stale_view["observation"] = read(views["carol-restored"])["observation"]
    stale = call("wallet", "show", "--db", carol, "--outpoint", restored["outpoint"], "--chain-view",
                 save(out / "stale.view.json", stale_view))
    require(stale["inclusion"] == "verified" and stale["observation_scope"] == "different_tip"
            and stale["current_spend"] == "unknown", "wallet reused an unspent observation from the earlier node tip")
    spent = call("wallet", "show", "--db", carol, "--outpoint", restored["outpoint"], "--chain-view",
                 views["carol-restored-spent"])
    require(spent["inclusion"] == "verified" and spent["current_spend"] == "spent", "mined onward spend was not observed")
    dave_db = out / "dave.sqlite"
    dave = receive(dave_db, "dave-payment", "restored-holder-transfer", DAVE, False)
    receipts = {"carol_received": first, "carol_frozen": frozen, "carol_restored": restored,
                "carol_restored_stale": stale, "carol_restored_spent": spent, "dave_received": dave}
    result = {"network": "regtest", "chain_evidence": "mined-peerless-bsv-node", "receipts": receipts,
              "assembled_txid": signed["txid"], "rebuilt_management_txids": rebuilt, "frozen_transfer_rejected": True}
    if profile.get("companion_funding") == "signed-p2pkh-v1":
        deployment = read(evidence / "deployment.operator.json")
        approved = deployment["policy"]
        require({key: value for key, value in approved.items() if key != "issuance"} == read(policy_file),
                "deployment and recipient policies differ")
        deployment_policy = save(out / "deployment-policy.json", approved)
        bootstrap_policy = save(out / "bootstrap-policy.json", {key: value for key, value in approved.items() if key != "anchor"})
        results = {}
        for name, operation in deployment["operations"].items():
            pin = bootstrap_policy if name == "anchor-funding" else deployment_policy
            intent = save(out / f"{name}.intent.json", operation["intent"])
            signatures = save(out / f"{name}.signatures.json", operation["signatures"])
            context = save(out / f"{name}.context.json", operation["context"])
            args = (operation["action"], "--policy", pin, "--intent", intent)
            prepared = call("prepare", *args)
            require(prepared["proving"] is None and prepared["signing"]["fee_satoshis"] > 0,
                    "native deployment must state the fee and request only a signature")
            rebuilt = call("assemble", *args, "--signatures", signatures, "--context", context)
            require(rebuilt["signed_transaction"] == operation["signed_transaction"] and rebuilt["txid"] == operation["txid"],
                    f"{name}: independent CLI did not reconstruct the mined deployment transaction")
            results[name] = {"txid": rebuilt["txid"], "byte_exact": True, "fee_satoshis": prepared["signing"]["fee_satoshis"]}

        require(f'{results["anchor-funding"]["txid"]}:0' == approved["anchor"], "funded anchor does not match the approved outpoint")
        anchor_intent = deployment["operations"]["anchor-funding"]["intent"]
        changed_fee = save(out / "wrong-funding-fee.json", {**anchor_intent, "fee_satoshis": anchor_intent["fee_satoshis"] + 1})
        call("prepare", "fund", "--policy", bootstrap_policy, "--intent", changed_fee,
             error="output does not match the locally approved deployment Script and amount")
        mint_intent = deployment["operations"]["issuer-mint"]["intent"]
        changed_lock = save(out / "wrong-mint-lock.json", {**mint_intent, "output_scripts": ["51"]})
        call("prepare", "issue", "--policy", deployment_policy, "--intent", changed_lock,
             error="output does not match the locally approved deployment Script and amount")
        result["deployment"] = results
    if "burn" in report:
        for name in ("partial-burn", "full-burn"):
            material = read(evidence / report["operator_operations"][name])
            intent = save(out / f"{name}.intent.json", material["intent"])
            prepared = call("prepare", "burn", "--policy", policy_file, "--intent", intent)
            require(prepared["signing"]["roles"][0]["key"] == DAVE, f"{name}: expected holder authorization")
            burn = assemble(name, material, intent)
            receipts[name] = verify_selected_output(name, name, {"kind": "burn", "units": 9,
                                                                 "outpoint": f'{burn["txid"]}:1'})
        remainder = receive(dave_db, "dave-remainder", "partial-burn", DAVE, False, units=9)
        consumed = call("wallet", "show", "--db", dave_db, "--outpoint", remainder["outpoint"], "--chain-view",
                        views["dave-remainder-spent"])
        require(consumed["inclusion"] == "verified" and consumed["current_spend"] == "spent",
                "the full burn did not consume the actual nine-unit remainder")
        alice = verify_selected_output("first-payment", "alice-retained", {"kind": "token", "units": 12,
                                       "owner": ALICE, "frozen": False, "outpoint": f'{report["cases"]["first-payment"]["txid"]}:1'})
        require(alice["current_spend"] == "unspent", "Alice's change was not observed at the final node tip")
        burned = receipts["partial-burn"]["units"] + receipts["full-burn"]["units"]
        require(burned + alice["units"] == profile["issued_units"], "burn receipts and outstanding supply disagree")
        receipts.update(dave_remainder=remainder, dave_remainder_spent=consumed, alice_retained=alice)
        result["supply"] = {"issued_units": profile["issued_units"], "burned_units": burned,
                            "outstanding_units": alice["units"]}
    return result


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
