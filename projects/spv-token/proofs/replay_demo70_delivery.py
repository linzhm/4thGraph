"""Replay a standalone SPV Token delivery from its extracted directory."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def replay_recursive(root):
    kit = root / "recursive"
    measured = json.loads((kit / "summary.json").read_bytes())
    with TemporaryDirectory(prefix="spv-token-cold-replay-") as scratch:
        command = [sys.executable, root / "spv-token", "wallet"]
        local = ["--db", Path(scratch) / "wallet.sqlite", "--recursive-verifier", kit / "payment-binding",
                 "--recursive-approval", kit / "approval.json"]

        def invoke(action, *args, rejection=None):
            result = subprocess.run([*command, action, *local, *args], cwd=scratch, capture_output=True, text=True)
            if rejection is not None:
                if result.returncode != 1 or rejection not in result.stderr:
                    raise ValueError("cold-wallet preparation failed to reject a frozen output")
                return "rejected"
            result.check_returncode()
            return json.loads(result.stdout)

        records = {}
        for stage in ("freeze", "unfreeze"):
            imported = invoke("import-recursive", "--policy", kit / "policy.json", "--expect", kit / f"{stage}-expect.json",
                              "--proof", kit / f"{stage}.receipt", "--inclusion", kit / f"{stage}-inclusion.json",
                              "--checkpoint", kit / f"{stage}-checkpoint.json")
            restored = invoke("show", "--outpoint", imported["outpoint"])
            if (imported["wallet_import"] != "added" or restored["frozen"] != (stage == "freeze")
                    or restored["units"] != 18 or restored["proof"] != "verified" or restored["inclusion"] != "verified"
                    or restored["ancestor_transactions_replayed"] != 0 or restored["current_spend"] != "unknown"):
                raise ValueError("portable wallet replay did not restore the intended receipt")
            records[stage] = restored
        if records["freeze"]["owner"] != records["unfreeze"]["owner"]:
            raise ValueError("portable management receipts changed holder")
        intent = ("--intent", kit / "onward-intent.json", "--offline-preview")
        rejected = invoke("prepare", "--outpoint", records["freeze"]["outpoint"], *intent,
                          rejection="a frozen wallet output cannot be transferred")
        preview = invoke("prepare", "--outpoint", records["unfreeze"]["outpoint"], *intent,
                         "--token-parent", kit / "active-parent.wire")
        if (preview["preparation"] != "offline-preview" or preview["wallet"]["spendable_at_selected_tip"]
                or preview["proving"]["public_signals"] != measured["onward_public_signals"]):
            raise ValueError("cold wallet's offline preview differs from the live regtest preparation")
        return {**records, "frozen_prepare": rejected, "onward_preview": preview["preparation"],
                "previous_live_regtest_replay": measured}


def replay_dual_lineage(root):
    kit = root / "dual-lineage"
    approval = json.loads((kit / "burn-approval.json").read_bytes())
    verifier = kit / "payment-binding"
    result = subprocess.check_output([sys.executable, kit / "verify-burn.pyz", "--verifier", verifier,
        "--image-id", approval["image_id"], "--merge-image-id", approval["merge_image_id"],
        "--expect", kit / "expect.json", "--receipt", kit / "burn.receipt", "--blocks", kit])
    verdict = json.loads(result)
    if (verdict["proof"] != "verified" or verdict["onward"]["units"] != 39
            or verdict["partial"]["burned_units"] != 9 or verdict["partial"]["continuing_units"] != 30
            or verdict["terminal"]["burned_units"] != 30 or verdict["terminal"]["continuing_units"] != 0
            or verdict["terminal"]["refund_satoshis"] != 1000 or verdict["ancestor_transactions_replayed"] != 0):
        raise ValueError("dual-issuance proof did not certify the Demo-70 burn sequence")

    with TemporaryDirectory(prefix="spv-token-dual-lineage-") as scratch:
        command = [sys.executable, root / "spv-token", "wallet"]
        wallets = {}
        for stage, suffix, name, units in (
            ("merge", "0", "merge-recipient", 40), ("merge", "1", "merge-change", 5),
            ("onward-payment", "", "onward", 39), ("partial-burn", "", "partial-survivor", 30),
        ):
            family = "merge" if stage == "merge" else "burn"
            stage_dir = kit / stage
            file = stage_dir / (f"wallet-expect-{suffix}.json" if suffix else "wallet-expect.json")
            local = ["--db", Path(scratch) / f"{name}.sqlite", "--recursive-verifier", verifier,
                     "--recursive-approval", kit / f"{family}-approval.json"]
            imported = json.loads(subprocess.check_output([*command, "import-recursive", *local,
                "--policy", kit / "policy.json", "--expect", file, "--proof", kit / f"{family}.receipt",
                "--inclusion", stage_dir / "inclusion.json", "--checkpoint", stage_dir / "checkpoint.json"], cwd=scratch))
            restored = json.loads(subprocess.check_output([*command, "show", *local,
                "--outpoint", imported["outpoint"]], cwd=scratch))
            if (imported["wallet_import"] != "added" or restored["proof"] != "verified" or restored["units"] != units
                    or restored["inclusion"] != "verified" or restored["ancestor_transactions_replayed"] != 0):
                raise ValueError(f"cold wallet restored a different {name} output")
            wallets[name] = restored
        terminal = json.loads((kit / "expect.json").read_bytes())["terminal"]["successor"]["Refund"]
        fake_coin = Path(scratch) / "refund-token.json"
        fake_coin.write_text(json.dumps({"outpoint": verdict["terminal"]["refund_outpoint"], "kind": "token",
            "owner": bytes(terminal["owner"]).hex(), "units": 1, "frozen": False}), encoding="utf-8")
        full = kit / "full-burn"
        rejected = subprocess.run([*command, "import-recursive", "--db", Path(scratch) / "refund.sqlite",
            "--recursive-verifier", verifier, "--recursive-approval", kit / "burn-approval.json",
            "--policy", kit / "policy.json", "--expect", fake_coin, "--proof", kit / "burn.receipt",
            "--inclusion", full / "inclusion.json", "--checkpoint", full / "checkpoint.json"],
            cwd=scratch, capture_output=True, text=True)
        if rejected.returncode != 1 or "recursive proof did not verify" not in rejected.stderr:
            raise ValueError("expected the wallet to reject crediting a terminal refund as a token")
    supply = json.loads((kit / "observed-supply.json").read_bytes())
    observed = supply["observed_unspent"]
    report = json.loads((root / "dual/evidence/continuing-proof-report.json").read_bytes())
    expected = {(row["outpoint"], row["owner"], row["units"]) for row in report["terminal"]}
    if (supply["scope"] != "isolated-regtest-confirmed-balances" or supply["tip"]["height"] != 122
            or any(item["status"] != "unspent" or item["tip_hash"] != supply["tip"]["block_hash"] for item in observed)
            or len(observed) != 4 or {(row["outpoint"], row["owner"], row["units"]) for row in observed} != expected
            or sum(item["units"] for item in observed) != 31 or supply["outstanding_units"] != 31):
        raise ValueError("expected the independently observed 31 outstanding units")
    return {"continuation": verdict, "wallets": wallets, "refund_token_import": "rejected",
            "previous_live_regtest_supply": supply}


def run(root):
    def invoke(executable, *args):
        result = subprocess.run([sys.executable, root / executable, *args], cwd=root, check=True, stdout=subprocess.PIPE)
        return json.loads(result.stdout)

    with TemporaryDirectory(prefix="spv-token-delivery-replay-") as scratch:
        exports = Path(scratch) / "two-slot"
        demo = invoke("spv-token", "demo", "--export", exports)
        selected = exports / "alice-to-bob"
        verified = invoke("spv-token", "verify", "--policy", exports / "policy.json",
                          "--expect", selected / "expect.json", "--headers", selected / "headers.json",
                          "--receipt", selected / "receipt.json")
    dual = invoke("replay_demo70_dual_wallet.py", "--cli", "spv-token", "--evidence", "dual/evidence", "--check-local-renewal")
    managed = invoke("replay_demo70_regtest_wallet.py", "--cli", "spv-token", "--evidence", "managed")
    preflight = invoke("spv-token", "testnet-preflight", "--checkpoint", "testnet/chronicle-checkpoint.json",
                       "--probe", "testnet/chronicle-coinbase.json")
    result = {"two_slot": {"actions": len(demo["actions"]), "selected_receipt": verified},
              "dual": dual, "managed": managed, "testnet_read_only_preflight": preflight}
    if (root / "recursive").is_dir():
        result["recursive_wallet"] = replay_recursive(root)
    if (root / "dual-lineage").is_dir():
        result["dual_lineage"] = replay_dual_lineage(root)
    return result


if __name__ == "__main__":
    print(json.dumps(run(Path(__file__).resolve().parent), indent=2, sort_keys=True))
