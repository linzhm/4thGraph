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
    return result


if __name__ == "__main__":
    print(json.dumps(run(Path(__file__).resolve().parent), indent=2, sort_keys=True))
