"""Re-admit a mined Demo-70 fixture after the CLI's read-only node checks."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from demo70_regtest import ManagedRegtest
from shared.transaction import Transaction


def read(path):
    return json.loads(path.read_bytes())


def save(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def require(condition, message):
    if not condition:
        raise ValueError(message)


class RegtestPreflight:
    def __init__(self, transport):
        self.transport = transport
        chain = self.transport.rpc("getblockchaininfo")
        require(chain["chain"] == "regtest", "the deployment replay requires an isolated regtest node")
        self.tip, self.height = chain["bestblockhash"], chain["blocks"]
        self.network_info = self.transport.rpc("getnetworkinfo")
        self.methods = []

    def rpc(self, method, *params):
        require(method in ("gettxout", "getmempoolinfo", "verifyscript", "getrawtransaction"),
                f"unexpected method in read-only deployment preflight: {method}")
        self.methods.append(method)
        return self.transport.rpc(method, *params)

    def report(self):
        return {"network": "regtest", "node": self.network_info["subversion"], "evidence": "peerless-regtest-rpc",
                "observed_tip": {"height": self.height, "block_hash": self.tip}}

    def ensure_tip(self):
        require(self.transport.rpc("getbestblockhash") == self.tip, "regtest tip changed during preflight")


def run(cli, evidence, out):
    report = read(evidence / "continuing-proof-report.json")
    budget = report["deployment_fee_budget"]
    deployment = read(evidence / "deployment.operator.json")
    policy = {**deployment["policy"], "network": "testnet"}
    bootstrap = {key: value for key, value in policy.items() if key != "anchor"}
    policy_file = save(out / "policy.json", policy)
    bootstrap_file = save(out / "bootstrap-policy.json", bootstrap)
    order = sorted(report["node"]["transactions"].items(), key=lambda row: row[1]["height"])
    funds = sum(name.startswith("proof-funding-") for name, _ in order)
    node = ManagedRegtest(budget["issuance_anchor_satoshis"], budget["companion_satoshis"], verifier_outputs=funds,
                          signed_funding=True, verifier_funding_fee=budget["companion_funding_fee_satoshis"])
    require(order[0][0] == "setup" and node.capital.txid() == order[0][1]["txid"],
            "replay capital differs from the exact funding fixture; generate a matching fixture first")

    # Import the same adapter packaged with the CLI. The test passes it only an isolated regtest RPC.
    sys.path[:0] = [str(cli / "projects/spv-token/client"), str(cli / "projects/spv-token/reference"),
                   str(cli / "projects/spv-token/recursion"), str(cli)]
    from managed_testnet import submit_managed
    from testnet_rpc import BsvRpc

    transport = BsvRpc(node.rpc.url, Path(os.environ["REGTEST_COOKIE"]))
    native = {operation["txid"]: operation for operation in deployment["operations"].values()}
    native_count = 0
    stages, received = {}, None
    restored = None
    for name, previous_run in order[1:]:
        directory = out / name
        directory.mkdir()
        saved = previous_run["txid"]
        if saved in native:
            operation = native[saved]
            original = operation["signed_transaction"]
            parents = [operation["intent"]["input"]["transaction"]]
            native_count += 1
        else:
            operation = read(evidence / report["operator_operations"][name])
            request = read(evidence / report["cases"][name]["spend_request"])
            original, parents = request["transaction_hex"], request["parents"]

        pin = bootstrap_file if name == "issuance-anchor" else policy_file
        intent = save(directory / "intent.json", operation["intent"])
        signatures = save(directory / "signatures.json", operation["signatures"])
        context = save(directory / "context.json", operation["context"])
        command = [sys.executable, str(cli), "assemble", operation["action"], "--policy", str(pin),
                   "--intent", str(intent), "--signatures", str(signatures), "--context", str(context)]
        if "proof" in operation:
            command += ["--proof", str(save(directory / "proof.json", operation["proof"]))]
        assembled = subprocess.run(command, capture_output=True, text=True, check=True)
        artifact = json.loads(assembled.stdout)
        require(artifact["signed_transaction"] == original, f"{name}: CLI changed the signed transaction bytes")
        save(directory / "assembled.json", artifact)

        preflight = RegtestPreflight(transport)
        checked = submit_managed(preflight, bootstrap if name == "issuance-anchor" else policy, artifact, check_only=True)
        require(checked["node_script"] == "verified" and checked["meets_observed_fee_floor"] is True,
                f"{name}: isolated node preflight is incomplete: {checked}")
        require(preflight.methods.count("gettxout") == len(parents) and "verifyscript" in preflight.methods,
                f"{name}: missing live outpoint or input Script checks")
        tx = Transaction.parse(bytes.fromhex(original))
        parents = tuple(Transaction.parse(bytes.fromhex(raw)) for raw in parents)
        node.include(name, tx, parents, height=previous_run["height"])
        stages[name] = {"preflight": checked, "rpc_methods": preflight.methods,
                        "mined": node.fixture.evidence["transactions"][name]}
        if name == "unfreeze-carol":
            restored = tx
        if name == "restored-holder-transfer":
            received = {"received": node.wallet_view(tx, 0), "source": node.wallet_view(restored, 0, spender=tx)}
            require(received["received"]["observation"]["status"] == "unspent"
                    and received["source"]["observation"]["status"] == "spent", "missing actual payment or re-spend evidence")

    require(native_count == 9 and len(stages) == 15 and received is not None, "expected the complete signed budget lifecycle")
    return {"scope": "isolated-regtest-node-admission", "native_preflight_count": native_count,
            "proof_preflight_count": len(stages) - native_count, "stages": stages, "onward_wallet_views": received}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("cli", "evidence", "output"):
        parser.add_argument(f"--{flag}", type=lambda p: Path(p).resolve(), required=True)
    args = parser.parse_args()
    try:
        args.output.mkdir()
        result = save(args.output / "summary.json", run(args.cli, args.evidence, args.output))
    except subprocess.CalledProcessError as error:
        parser.exit(1, f"deployment CLI failed: {error.stderr}\n")
    except (KeyError, OSError, ValueError) as error:
        parser.exit(1, f"deployment node replay failed: {error}\n")
    print(result)


if __name__ == "__main__":
    main()
