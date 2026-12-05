"""Replay a standalone SPV Token delivery from its extracted directory."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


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
    return {"two_slot": {"actions": len(demo["actions"]), "selected_receipt": verified},
            "dual": dual, "managed": managed, "testnet_read_only_preflight": preflight}


if __name__ == "__main__":
    print(json.dumps(run(Path(__file__).resolve().parent), indent=2, sort_keys=True))
