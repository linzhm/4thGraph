"""Exercise a cold CLI wallet during an isolated managed Demo-70 replay."""

import json
import os
from shutil import copyfile
import subprocess
import sys


class RecursiveWalletReplay:
    def __init__(self, cli, kit, output, policy, url, cookie):
        self.kit = kit
        self.output = output
        output.mkdir()
        self.cli = [sys.executable, str(cli), "wallet"]
        self.wallet = ["--db", str(output / "cold.sqlite"), "--recursive-verifier", str(kit / "payment-binding"),
                       "--recursive-approval", str(kit / "approval.json")]
        self.node = ["--rpc-url", url, "--cookie", str(cookie)]
        self.policy = self.save("policy.json", policy)
        self.env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
        self.results = {}

    def save(self, name, value):
        path = self.output / name
        path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return path

    def call(self, command, *arguments, rejects=None):
        result = subprocess.run([*self.cli, command, *self.wallet, *map(str, arguments)],
                                cwd=self.output, capture_output=True, text=True, env=self.env)
        if rejects is not None:
            if result.returncode != 1 or rejects not in result.stderr:
                raise ValueError(f"expected CLI to reject recursive wallet operation: {rejects}")
            return "rejected"
        result.check_returncode()
        return json.loads(result.stdout)

    def import_stage(self, name, tx, packet, block, owner, intent):
        frozen = name == "freeze-carol"
        stage = "freeze" if frozen else "unfreeze"
        outpoint = f"{tx.txid()}:0"
        expected = {"kind": "token", "outpoint": outpoint, "owner": owner, "units": 18, "frozen": frozen}
        expectation = self.save(f"{stage}-expect.json", expected)
        inclusion = self.save(f"{stage}-inclusion.json",
                              {key: packet[key] for key in ("header", "height", "index", "leaf_count", "siblings")})
        checkpoint = self.save(f"{stage}-checkpoint.json",
                               {"network": "regtest", "height": block["height"], "block_hash": block["block_hash"]})
        args = ("--policy", self.policy, "--expect", expectation, "--proof", self.kit / f"{stage}.receipt",
                "--inclusion", inclusion, "--checkpoint", checkpoint)
        accepted = self.call("import-recursive", *args)
        if accepted["wallet_import"] != "added" or accepted["ancestor_transactions_replayed"] != 0:
            raise ValueError("the empty cold wallet must verify and credit the exact receipt once")
        if self.call("import-recursive", *args)["wallet_import"] != "already_known":
            raise ValueError("the cold wallet must deduplicate the same outpoint")
        live = (*self.node, "--checkpoint", checkpoint, "--outpoint", outpoint)
        restored = self.call("show", *live)
        if (restored["frozen"] != frozen or restored["owner"] != owner or restored["units"] != 18
                or restored["inclusion"] != "verified" or restored["current_spend"] != "unspent"
                or restored["spendable_at_selected_tip"] != (not frozen)):
            raise ValueError("the cold wallet restored a different coin or misreported its live permissions")
        self.results[stage] = {"import": accepted, "restored": restored}
        if frozen:
            self.frozen_parent = self.output / "frozen-parent.wire"
            self.frozen_parent.write_bytes(tx.serialize())
            self.results[stage]["prepare"] = self.call("prepare", *live, "--intent", self.save("frozen-intent.json", {}),
                                                       rejects="a frozen wallet output cannot be transferred")
        else:
            self.active = live
            self.consumed_verifier = intent["verifier"]

    def prepare_onward(self, tx, intent, operation):
        parent = self.output / "active-parent.wire"
        parent.write_bytes(tx.serialize())
        self.intent = self.save("onward-intent.json", intent)
        self.results["missing_parent_prepare"] = self.call(
            "prepare", *self.active, "--intent", self.intent,
            rejects="requires the exact signed token parent transaction")
        self.results["wrong_parent_prepare"] = self.call(
            "prepare", *self.active, "--intent", self.intent, "--token-parent", self.frozen_parent,
            rejects="does not match the recursively verified outpoint")
        spent_fee = self.save("spent-fee-intent.json", {**intent, "verifier": self.consumed_verifier})
        self.results["spent_fee_prepare"] = self.call(
            "prepare", *self.active, "--intent", spent_fee, "--token-parent", parent,
            rejects="requires an unspent verifier funding output")
        self.prepare = (*self.active, "--intent", self.intent, "--token-parent", parent)
        onward = self.call("prepare", *self.prepare)
        if (onward["intent"] != operation["intent"] or onward["proving"]["public_signals"] != operation["proof"]["public_signals"]
                or onward["wallet"]["verifier_funding"]["current_spend"] != "unspent"):
            raise ValueError("the cold wallet must prepare both exact inputs and the independently mined proving statement")
        self.results["onward"] = onward["wallet"]
        self.results["onward_public_signals"] = onward["proving"]["public_signals"]

    def check_consumed(self):
        self.results["consumed_prepare"] = self.call(
            "prepare", *self.prepare, rejects="requires confirmed, unspent evidence at the selected tip")
        self.save("summary.json", self.results)
        for name in ("approval.json", "payment-binding", "freeze.receipt", "unfreeze.receipt"):
            copyfile(self.kit / name, self.output / name)
