"""Qualify mined dual-issuance and merge receipts through standalone wallets."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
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


def run(cli, evidence, out):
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

    def prepare_and_rebuild(name, holder):
        material = read(evidence / report["operator_operations"][name])
        intent = save(out / f"{name}.intent.json", material["intent"])
        args = ("transfer", "--policy", policy, "--intent", intent)
        prepared = call("prepare", *args)
        require(prepared["signing"]["roles"][0]["key"] == OWNERS[holder], f"{name}: unexpected holder approval")
        flags = [item for key in ("signatures", "proof", "context")
                 for item in (f"--{key}", save(out / f"{name}.{key}.json", material[key]))]
        signed = call("assemble", *args, *flags)
        require(signed["signed_transaction"] == read(requests[name])["transaction_hex"], f"{name}: byte mismatch")

    receipts = {}
    changes = {}
    rights_txid = report["cases"]["genesis-right"]["txid"]
    for vout, (name, holder, receiver, incoming, change) in enumerate((
            ("a", "alice", "carol", 18, 12), ("b", "bob", "dave", 27, 13))):
        split_name, transfer_name = f"split-{name}", f"transfer-{name}"
        prepare_and_rebuild(split_name, holder)
        prepare_and_rebuild(transfer_name, holder)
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
        return result

    ordered = report["ordered_transactions"]
    merged = {}
    for coin, name in zip(report["merge"]["outputs"], ("merge-recipient", "merge-change"), strict=True):
        expectation = save(out / f"{name}.expect.json", {"kind": "token", **coin})
        wallet = out / f"{name}.sqlite"
        args = ("--db", wallet, "--policy", policy, "--expect", expectation, *request_flags(ordered))
        first = call("wallet", "import", *args)
        second = call("wallet", "import", *args)
        require(first["wallet_import"] == "added" and second["wallet_import"] == "already_known",
                "merged coin must be credited exactly once")
        shown = call("wallet", "show", "--db", wallet, "--outpoint", coin["outpoint"], "--chain-view", views[name])
        require(shown["inclusion"] == "verified" and shown["current_spend"] == "unspent"
                and shown["issuance_rights"] == [f"{rights_txid}:0", f"{rights_txid}:1"],
                "merged coin lacks both issuance paths or an unspent observation")
        merged[name] = shown

    expectation = out / "merge-recipient.expect.json"
    for name, holder in (("a", "carol"), ("b", "dave")):
        call("verify-lineage", "--policy", policy, "--expect", expectation,
             *request_flags(report["lineages"][name] + ["merge"]), error="preceding transaction")
        consumed = call("wallet", "show", "--db", out / f"{holder}.sqlite", "--outpoint", receipts[name]["outpoint"],
                        "--chain-view", views[f"merge-input-{name}-spent"])
        require(consumed["current_spend"] == "spent" and consumed["observed_tip"] == merged["merge-recipient"]["observed_tip"],
                "merge must consume both inputs at the same adopted tip")
    wrong = save(out / "wrong-merge-verifier.json", {**pins, "merge_verifier_lock_sha256": pins["verifier_lock_sha256"]})
    call("verify-lineage", "--policy", wrong, "--expect", expectation, *request_flags(ordered), error="pinned verifier")
    require(sum(row["units"] for row in (*merged.values(), *changes.values())) == 70,
            "issued supply differs from the four remaining outputs")
    return {**result, "merge_outputs": merged, "post_merge_supply": 70}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    try:
        with TemporaryDirectory(prefix="spv-dual-regtest-wallets-") as directory:
            result = run(args.cli.resolve(), args.evidence.resolve(), Path(directory))
    except (OSError, KeyError, ValueError) as error:
        parser.exit(1, f"dual issuance wallet replay failed: {error}\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
