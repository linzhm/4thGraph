"""Qualify mined dual-issuance, merge and burn receipts through standalone wallets."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from struct import pack
import subprocess
import sys
from tempfile import TemporaryDirectory


OWNERS = {
    "alice": "03b97043e785118cf1631581699ff36bf3907467dc5b83f6edb83b1e1aa6495f6b",
    "bob": "038b1602a1832140b28e6d7660938ed3799cf1f71e9cd600f26a17bd0cd32d8d4e",
    "carol": "021ace543af5a7968fce0bcd5b5f4cd054c0026a0333d879fb248dc82f1c781579",
    "dave": "02a06f6606d26b3a61c0d759145bbf95a1a5ae5c45aaf6cc8707af4ec958ffbbf1",
}


def read(path):
    return json.loads(path.read_text())


def save(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def require(condition, message):
    if not condition:
        raise ValueError(message)


def run(cli, evidence, out, *, check_local_renewal=False):
    report = read(evidence / "continuing-proof-report.json")
    profile = report["profile"]
    require(report["chain_inclusion"] == "isolated-regtest-confirmed" and profile["issuance_right_count"] == 2,
            "expected the mined dual-issuance fixture")
    pins = {"schema": "spv-token.demo70-lineage-policy/1", "network": "regtest",
            "anchor": report["approved_anchor"], "profile_sha256": report["profile_sha256"],
            "state_encoding": profile["state_encoding"], "issuance_right_count": 2,
            "token_code_sha256": report["token_code_sha256"], "profile": profile,
            "verifier_lock_sha256": report["verifier_sha256"], "chronicle_activation_height": 2}
    if "merge" in report:
        linked = read(evidence / "merge/same-spend-lock-build.json")
        lock = bytes.fromhex(linked["artifact"]["script_hex"])
        require(len(lock) == report["merge"]["verifier_bytes"] > 0xffff
                and sha256(b"\xfe" + pack("<I", len(lock)) + lock).hexdigest()
                == report["merge"]["verifier_script_field_sha256"], "merge verifier differs from the pinned script field")
        pins["merge_verifier_lock_sha256"] = sha256(lock).hexdigest()
    policy = save(out / "policy.json", pins)
    requests = {name: evidence / report["cases"][name]["spend_request"] for name in report["ordered_transactions"]}
    views = {name: evidence / path for name, path in report["wallet_views"].items()}

    def call(*args, error=None):
        result = subprocess.run([sys.executable, str(cli), *map(str, args)], capture_output=True, text=True)
        if error is not None:
            require(result.returncode == 1 and error in result.stderr, f"expected rejection containing {error!r}")
            return None
        require(result.returncode == 0, result.stderr.strip())
        return json.loads(result.stdout)

    def request_flags(path):
        return [item for name in path for item in ("--spend-request", requests[name])]

    def expect(outpoint, owner, units, name):
        return save(out / f"{name}.expect.json", {"kind": "token", "outpoint": outpoint, "owner": OWNERS[owner],
                                                  "units": units})

    def prepare_and_rebuild(name, owners, *, wallet=None):
        material = read(evidence / report["operator_operations"][name])
        intent = save(out / f"{name}.intent.json", material["intent"])
        args = (material["action"], "--policy", policy, "--intent", intent)
        if wallet:
            coin, database, view = wallet
            payment = {key: value for key, value in material["intent"].items() if key != "token"}
            payment_path = save(out / f"{name}.wallet-intent.json", payment)
            prepared = call("wallet", "prepare", "--db", database, "--outpoint", coin, "--chain-view", view,
                            "--intent", payment_path)
            require(prepared["intent"] == material["intent"], f"{name}: wallet selected a different input")
        else:
            prepared = call("prepare", *args)
        roles = prepared["signing"]["roles"]
        require([role["key"] for role in roles[:-1]] == owners and roles[-1]["role"] == "sponsor",
                f"{name}: unexpected holder or sponsor approval")
        require(prepared["proving"]["public_signals"] == material["proof"]["public_signals"],
                f"{name}: proof request differs from the mined spend")
        proof_path = save(out / f"{name}.proof.json", material["proof"])
        context = save(out / f"{name}.context.json", material["context"])
        approvals = save(out / f"{name}.signatures.json", material["signatures"])
        common = (*args, "--proof", proof_path, "--context", context)
        signed = call("assemble", *common, "--signatures", approvals)
        require(signed["signed_transaction"] == read(requests[name])["transaction_hex"], f"{name}: byte mismatch")
        if material["action"] == "merge":
            wrong_approvals = dict(material["signatures"], **{"holder-right": material["signatures"]["holder-left"]})
            wrong = save(out / "merge.wrong-signatures.json", wrong_approvals)
            call("assemble", *common, "--signatures", wrong, error="Error evaluating the script")
            changed = {**material["intent"], "recipient": {**material["intent"]["recipient"], "units": 39}}
            changed_intent = save(out / "merge.changed-intent.json", changed)
            call("assemble", "merge", "--policy", policy, "--intent", changed_intent, "--proof", proof_path,
                 "--context", context, "--signatures", approvals, error="proof public signals do not match")
        return prepared

    receipts = {}
    changes = {}
    rights_txid = report["cases"]["genesis-right"]["txid"]
    for vout, (name, holder, receiver, incoming, change) in enumerate((
            ("a", "alice", "carol", 18, 12), ("b", "bob", "dave", 27, 13))):
        split_name, transfer_name = f"split-{name}", f"transfer-{name}"
        prepare_and_rebuild(split_name, [OWNERS[holder]])
        prepare_and_rebuild(transfer_name, [OWNERS[holder]])
        path = report["lineages"][name]
        outpoint = f'{report["cases"][transfer_name]["txid"]}:0'
        expected = expect(outpoint, receiver, incoming, transfer_name)
        wallet = out / f"{receiver}.sqlite"
        imported = call("wallet", "import", "--db", wallet, "--policy", policy, "--expect", expected,
                        *request_flags(path))
        require(imported["issuance_right"] == f"{rights_txid}:{vout}", "wallet selected the wrong issuance right")
        observed = call("wallet", "show", "--db", wallet, "--outpoint", outpoint, "--chain-view", views[transfer_name])
        require(observed["inclusion"] == "verified" and observed["current_spend"] == "unspent",
                "recipient did not receive an available mined output")
        receipts[name] = observed
        other_right = "b" if name == "a" else "a"
        substituted = [path[0], report["lineages"][other_right][1], *path[2:]]
        call("verify-lineage", "--policy", policy, "--expect", expected, *request_flags(substituted),
             error="preceding transaction")
        remaining = expect(f'{report["cases"][split_name]["txid"]}:1', holder, change, f"change-{name}")
        changes[name] = call("verify-lineage", "--policy", policy, "--expect", remaining, "--chain-view", views[f"change-{name}"],
                             *request_flags(path[:-1]))
        require(changes[name]["current_spend"] == "unspent", "split change was not observed at the tip")

    require(receipts["a"]["observed_tip"] == receipts["b"]["observed_tip"], "merge parents have different adopted tips")
    require(sum(row["units"] for row in (*receipts.values(), *changes.values())) == 70, "issued supply differs from unspent outputs")
    result = {"network": "regtest", "issued_units": 70, "asset_id": profile["asset_id"],
              "profile_sha256": report["profile_sha256"], "merge_parents": list(receipts.values()), "change": changes,
              "merge_status": report.get("merge_status", "requires-merge-enabled-policy")}
    if "merge" not in report:
        require(not check_local_renewal, "local renewal requires the mined full lifecycle fixture")
        return result

    if "merge" in report["operator_operations"]:
        assembled = prepare_and_rebuild("merge", [row["owner"] for row in report["merge"]["inputs"]])
        roles = assembled["signing"]["roles"]
        require([row["role"] for row in roles] == ["holder-left", "holder-right", "sponsor"]
                and [row["outpoint"] for row in roles] == [*report["cases"]["merge"]["token_prevouts"],
                                                           report["cases"]["merge"]["verifier_prevout"]]
                and [row["units"] for row in assembled["signing"]["outputs"]] == [40, 5],
                "merge signing request differs from the confirmed inputs or outputs")
        result["merge_assembly"] = {"txid": report["cases"]["merge"]["txid"], "byte_exact": True,
                                    "rejected": ["wrong-right-holder", "changed-payment-with-old-proof"]}

    ordered = report["ordered_transactions"]

    def through(name):
        return ordered[:ordered.index(name) + 1]

    def verified_output(coin, label, view, path):
        expect_path = save(out / f"{label}.expect.json", {"kind": "token", **coin})
        return call("verify-lineage", "--policy", policy, "--expect", expect_path, "--chain-view", views[view],
                    *request_flags(path))

    def restore(wallet, name, outpoint):
        return call("wallet", "show", "--db", wallet, "--outpoint", outpoint, "--chain-view", views[name])

    merged = {}
    for coin, name in zip(report["merge"]["outputs"], ("merge-recipient", "merge-change"), strict=True):
        expectation = save(out / f"{name}.expect.json", {"kind": "token", **coin})
        wallet = out / f"{name}.sqlite"
        args = ("--db", wallet, "--policy", policy, "--expect", expectation, *request_flags(through("merge")))
        first = call("wallet", "import", *args)
        second = call("wallet", "import", *args)
        require(first["wallet_import"] == "added" and second["wallet_import"] == "already_known",
                "merged coin must be credited exactly once")
        shown = restore(wallet, name, coin["outpoint"])
        require(shown["inclusion"] == "verified" and shown["current_spend"] == "unspent"
                and shown["issuance_rights"] == [f"{rights_txid}:0", f"{rights_txid}:1"],
                "merged coin lacks both issuance paths or an unspent observation")
        merged[name] = shown

    expectation = out / "merge-recipient.expect.json"
    for name, holder in (("a", "carol"), ("b", "dave")):
        call("verify-lineage", "--policy", policy, "--expect", expectation,
             *request_flags(report["lineages"][name] + ["merge"]), error="preceding transaction")
        consumed = restore(out / f"{holder}.sqlite", f"merge-input-{name}-spent", receipts[name]["outpoint"])
        require(consumed["current_spend"] == "spent" and consumed["observed_tip"] == merged["merge-recipient"]["observed_tip"],
                "merge must consume both inputs at the same adopted tip")
    wrong = save(out / "wrong-merge-verifier.json", {**pins, "merge_verifier_lock_sha256": pins["verifier_lock_sha256"]})
    call("verify-lineage", "--policy", wrong, "--expect", expectation, *request_flags(through("merge")), error="pinned verifier")
    require(sum(row["units"] for row in (*merged.values(), *changes.values())) == 70,
            "issued supply differs from the four remaining outputs")
    result.update(merge_outputs=merged, post_merge_supply=70)
    if "onward_payment" not in report:
        require(not check_local_renewal, "local renewal requires the mined full lifecycle fixture")
        return result

    payment = report["onward_payment"]
    r1, r2, retained = (payment[key] for key in ("input", "recipient", "change"))
    r1_wallet = out / "merge-recipient.sqlite"
    r2_wallet = out / "r2.sqlite"
    require((r1["units"], r2["units"], retained["units"]) == (40, 39, 1) and retained["owner"] == r1["owner"],
            "R1 onward payment has the wrong balance or change owner")
    prepare_and_rebuild("onward-payment", [r1["owner"]], wallet=(r1["outpoint"], r1_wallet, views["merge-recipient"]))
    sent = restore(r1_wallet, "r1-payment-spent", r1["outpoint"])
    r2_expectation = save(out / "r2.expect.json", {"kind": "token", **r2})
    call("wallet", "import", "--db", r2_wallet, "--policy", policy, "--expect", r2_expectation,
         *request_flags(through("onward-payment")))
    r2_received = restore(r2_wallet, "r2-payment", r2["outpoint"])
    require(sent["current_spend"] == "spent" and r2_received["inclusion"] == "verified"
            and r2_received["current_spend"] == "unspent" and r2_received["observed_tip"] == sent["observed_tip"],
            "R1 and R2 do not agree on the mined onward payment at the adopted tip")

    burn = report["burn"]
    records = []
    for phase, units in (("partial", 9), ("full", 30)):
        name = f"{phase}-burn"
        prepare_and_rebuild(name, [r2["owner"]])
        target = save(out / f"{name}.expect.json", {"kind": "burn", "units": units,
                                                   "outpoint": burn[phase]["record_outpoint"]})
        receipt = call("verify-lineage", "--policy", policy, "--expect", target, "--chain-view", views[name],
                       *request_flags(through(name)))
        require(receipt["inclusion"] == "verified", f"{name}: burn record was not confirmed")
        records.append(receipt)

    remainder = {"outpoint": burn["partial"]["continuing_outpoint"], "owner": r2["owner"], "units": 30}
    target = save(out / "r2-remainder.expect.json", {"kind": "token", **remainder})
    call("wallet", "import", "--db", r2_wallet, "--policy", policy, "--expect", target,
         *request_flags(through("partial-burn")))
    partial_remainder = restore(r2_wallet, "r2-remainder", remainder["outpoint"])
    require(partial_remainder["current_spend"] == "unspent"
            and restore(r2_wallet, "r2-payment-spent", r2["outpoint"])["current_spend"] == "spent"
            and restore(r2_wallet, "r2-remainder-spent", remainder["outpoint"])["current_spend"] == "spent",
            "R2 receipts must record both exact burn inputs as spent")
    refund = save(out / "refund.expect.json", {"kind": "token", "outpoint": burn["full"]["refund_outpoint"],
                                               "owner": r2["owner"], "units": 1})
    call("verify-lineage", "--policy", policy, "--expect", refund, *request_flags(through("full-burn")),
         error="output does not carry the pinned token Script")

    terminal = []
    final_views = ("change-a", "change-b", "merge-change", "r1-change")
    paths = (report["lineages"]["a"][:-1], report["lineages"]["b"][:-1], through("merge"), through("onward-payment"))
    for coin, name, path in zip(report["terminal"], final_views, paths, strict=True):
        receipt = verified_output(coin, f"final-{name}", f"final-{name}", path)
        require(receipt["current_spend"] == "unspent" and receipt["observed_tip"] == records[-1]["observed_tip"],
                "remaining coin is not observed unspent at the final burn tip")
        terminal.append(receipt)
    require([row["units"] for row in terminal] == [12, 13, 5, 1] and sum(r["units"] for r in records) == 39,
            "independent wallet reconciliation did not leave 31 outstanding units")
    result["lifecycle"] = {"r1_before_payment": merged["merge-recipient"], "r1_after_payment": sent,
                           "r2_received": r2_received, "r2_partial_remainder": partial_remainder,
                           "burn_records": records, "terminal": terminal, "outstanding_units": 31}
    if check_local_renewal:
        def renew(db, name, coin):
            expected = save(out / f"renew-{name}.expect.json", {"kind": "token", **coin})
            return call("wallet", "renew", "--db", db, "--policy", policy, "--expect", expected,
                        "--spend-request", requests[name])

        checks = {}
        expected_merge = save(out / "renew-merge.expect.json", {"kind": "token", **r1})
        for holder in ("r1", "r2"):
            wallet = out / f"{holder}-checkpoint.sqlite"
            for branch, coin in zip(("a", "b"), report["merge"]["inputs"], strict=True):
                expected = save(out / f"renew-{holder}-{branch}.expect.json", {"kind": "token", **coin})
                call("wallet", "import", "--db", wallet, "--policy", policy, "--expect", expected,
                     *request_flags(report["lineages"][branch]))
                call("wallet", "checkpoint", "--db", wallet, "--outpoint", coin["outpoint"])
                if branch == "a":
                    call("wallet", "renew", "--db", wallet, "--policy", policy, "--expect", expected_merge,
                         "--spend-request", requests["merge"], error="missing wallet checkpoint for token input")

            # Remove the replay history from this temporary receiver database before testing renewals.
            with sqlite3.connect(wallet) as db:
                db.execute("DROP TABLE token_receipts")
                db.execute("VACUUM")
            if holder == "r1":
                wrong = read(requests["merge"])
                wrong["utxo_heights"][0] -= 1
                call("wallet", "renew", "--db", wallet, "--policy", policy, "--expect", expected_merge,
                     "--spend-request", save(out / "renew-wrong-height.json", wrong),
                     error="direct parent differs from the wallet checkpoint")
                wrong_policy = save(out / "renew-wrong-policy.json", {**pins, "profile_sha256": "00" * 32})
                call("wallet", "renew", "--db", wallet, "--policy", wrong_policy, "--expect", expected_merge,
                     "--spend-request", requests["merge"], error="wallet checkpoint differs from the selected policy")

            checkpoint = renew(wallet, "merge", r1)
            require(checkpoint["issuance_rights"] == [f"{rights_txid}:0", f"{rights_txid}:1"]
                    and checkpoint["execution_verifier_lock_sha256"] == pins["merge_verifier_lock_sha256"],
                    "the renewed merge checkpoint must retain both issuance rights and its execution verifier")
            require(renew(wallet, "merge", r1)["wallet_checkpoint"] == "already_known",
                    "repeated renewal must preserve one wallet checkpoint")
            hops = [checkpoint]
            if holder == "r2":
                hops.extend((renew(wallet, "onward-payment", r2), renew(wallet, "partial-burn", remainder)))
            for row in hops:
                require(row["scope"] == "wallet-local-parent-checkpoints" and row["ancestor_transactions_replayed"] == 0
                        and len(row["stages"]) == 1, "renewal must validate one current stage with zero ancestor replays")
            view_name = "merge-recipient" if holder == "r1" else "r2-remainder"
            restored = restore(wallet, view_name, hops[-1]["outpoint"])
            require(restored["inclusion"] == "verified" and restored["current_spend"] == "unspent",
                    "a locally renewed outpoint must match the mined wallet receipt")
            checks[holder] = {"renewals": hops, "restored": restored}
        result["wallet_local_renewal"] = {"wallets": checks, "ancestor_transactions_replayed": 0,
                                          "portable_recursive_renewal": "pending"}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--check-local-renewal", action="store_true", help="check bounded renewal in two independently seeded wallets")
    args = parser.parse_args()
    try:
        with TemporaryDirectory(prefix="spv-dual-regtest-wallets-") as directory:
            result = run(args.cli.resolve(), args.evidence.resolve(), Path(directory),
                         check_local_renewal=args.check_local_renewal)
    except (OSError, KeyError, ValueError) as error:
        parser.exit(1, f"dual issuance wallet replay failed: {error}\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
