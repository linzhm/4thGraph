"""Re-admit a mined Demo-70 fixture after the CLI's read-only node checks."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from demo70_regtest import ManagedRegtest
from replay_demo70_regtest_wallet import CAROL, DAVE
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
        require(method in ("gettxout", "getmempoolinfo", "verifyscript", "getrawtransaction", "getblockhash",
                           "getblockheader", "getmerkleproof2"),
                f"unexpected method in read-only deployment preflight: {method}")
        self.methods.append(method)
        return self.transport.rpc(method, *params)

    def report(self):
        return {"network": "regtest", "node": self.network_info["subversion"], "evidence": "peerless-regtest-rpc",
                "observed_tip": {"height": self.height, "block_hash": self.tip}}

    def ensure_tip(self):
        require(self.transport.rpc("getbestblockhash") == self.tip, "regtest tip changed during preflight")

    def block_at(self, height):
        return self.transport.block_at(height)

    def header(self, block):
        return self.transport.header(block)

    def observe(self, transaction, vout):
        from testnet_rpc import observe_outpoint

        return observe_outpoint(self, transaction, vout)


def run(cli, evidence, out, renewal=None, recursive_wallet=None):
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
                          signed_funding=True, verifier_funding_fee=budget["companion_funding_fee_satoshis"],
                          anchor_funding_fee=budget.get("issuance_anchor_funding_fee_satoshis", 1_000),
                          setup_fee=budget.get("setup_fee_satoshis", 1_000))
    require(order[0][0] == "setup" and node.capital.txid() == order[0][1]["txid"],
            "replay capital differs from the exact funding fixture; generate a matching fixture first")

    # Import the same adapter packaged with the CLI. The test passes it only an isolated regtest RPC.
    sys.path[:0] = [str(cli / "projects/spv-token/client"), str(cli / "projects/spv-token/reference"),
                   str(cli / "projects/spv-token/recursion"), str(cli)]
    from managed_testnet import live_receipt, submit_managed
    from testnet_rpc import BsvRpc, export_probe, fee_at_floor, node_amount, verify_probe
    from wallet_store import import_coin, prepare_payment, show_coin

    transport = BsvRpc(node.rpc.url, Path(os.environ["REGTEST_COOKIE"]))
    mining_floor = node_amount(transport.rpc("getsettings")["minminingtxfee"])
    native = {operation["txid"]: operation for operation in deployment["operations"].values()}
    native_count = 0
    stages, received = {}, None
    issuance_receipts = {}
    management_receipts = {}
    management_stages = ("freeze-carol", "unfreeze-carol")
    first_payment_receipt = None
    receipts, wallet_run = None, None
    restored = None
    carol_wallet, dave_wallet = out / "carol.sqlite", out / "dave.sqlite"
    cold_wallet = None
    if recursive_wallet is not None:
        from replay_demo70_recursive_wallet import RecursiveWalletReplay

        cold_wallet = RecursiveWalletReplay(cli, recursive_wallet, out / "recursive-wallet", deployment["policy"],
                                            transport.url, Path(os.environ["REGTEST_COOKIE"]))

    def lineage_requests(last_stage):
        lineage = report["lineage_replay"]
        return [read(evidence / report["cases"][stage]["spend_request"]) for stage in lineage[:lineage.index(last_stage) + 1]]

    def expected_coin(transaction, owner):
        return {"outpoint": f"{transaction.txid()}:0", "kind": "token", "units": 18, "owner": owner, "frozen": False}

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
        wanted = operation["intent"]
        if name == "restored-holder-transfer":
            snapshot = RegtestPreflight(transport)
            source_before = export_probe(snapshot, restored.txid())
            source_expected = expected_coin(restored, CAROL)
            imported = import_coin(carol_wallet, policy, source_expected, lineage_requests("unfreeze-carol"))
            require(imported["wallet_import"] == "added", "expected an independently imported source coin")
            next_payment = {key: value for key, value in wanted.items() if key != "token"}
            if cold_wallet is not None:
                cold_wallet.prepare_onward(restored, next_payment, operation)
            wallet_run = prepare_payment(carol_wallet, source_expected["outpoint"], next_payment,
                                         node=snapshot, receipt=source_before)
            require(wallet_run["intent"] == wanted and wallet_run["wallet"]["verifier_funding"]["current_spend"] == "unspent"
                    and wallet_run["proving"]["public_signals"] == operation["proof"]["public_signals"],
                    "wallet must use both exact available inputs for the mined transfer")
            save(directory / "wallet-plan.json", wallet_run)
            wanted = wallet_run["intent"]
        intent = save(directory / "intent.json", wanted)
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
        mining_fee = fee_at_floor(checked["transaction_bytes"], mining_floor)
        checked["fee_satoshis_at_observed_mining_floor"] = mining_fee
        checked["meets_observed_mining_floor"] = checked["fee_satoshis"] >= mining_fee
        require(checked["node_script"] == "verified" and checked["meets_observed_fee_floor"] is True,
                f"{name}: isolated node preflight is incomplete: {checked}")
        require(preflight.methods.count("gettxout") == len(parents) and "verifyscript" in preflight.methods,
                f"{name}: missing live outpoint or input Script checks")
        tx = Transaction.parse(bytes.fromhex(original))
        parents = tuple(Transaction.parse(bytes.fromhex(raw)) for raw in parents)
        node.include(name, tx, parents, height=previous_run["height"])
        stages[name] = {"preflight": checked, "rpc_methods": preflight.methods,
                        "mined": node.fixture.evidence["transactions"][name]}
        if name in ("genesis-right", "authorized-mint", "first-payment", *management_stages):
            snapshot = RegtestPreflight(transport)
            height = previous_run["height"]
            receipt = export_probe(snapshot, tx.txid(), height=height, raw=tx.serialize())
            selected_header = snapshot.header(snapshot.block_at(height))
            verified_block = verify_probe(receipt, selected_header, height)
            require(verified_block["block_hash"] == stages[name]["mined"]["blockhash"],
                    f"{name}: receipt differs from the mined block")
            save(directory / "inclusion.receipt.json", receipt)
            if name == "first-payment":
                first_payment_receipt = verified_block
            elif name in management_stages:
                management_receipts[name] = verified_block
                if cold_wallet is not None:
                    cold_wallet.import_stage(name, tx, receipt, verified_block, CAROL, operation["intent"])
            else:
                issuance_receipts[name] = verified_block
        if name == "unfreeze-carol":
            restored = tx
        if name == "restored-holder-transfer":
            received = {"received": node.wallet_view(tx, 0), "source": node.wallet_view(restored, 0, spender=tx)}
            require(received["received"]["observation"]["status"] == "unspent"
                    and received["source"]["observation"]["status"] == "spent", "missing actual payment or re-spend evidence")
            snapshot = RegtestPreflight(transport)
            onward = export_probe(snapshot, tx.txid())
            source_height = stages["unfreeze-carol"]["mined"]["height"]
            source = export_probe(snapshot, restored.txid(), height=source_height, raw=restored.serialize())
            require(snapshot.methods.count("getrawtransaction") == 1 and snapshot.methods.count("getmerkleproof2") == 2,
                    "a supplied signed source transaction must need only its Merkle proof")
            requests = lineage_requests(name)
            recipient_expected = expected_coin(tx, DAVE)
            source_expected = expected_coin(restored, CAROL)
            verified = live_receipt(snapshot, policy, recipient_expected, requests, onward)
            spent = live_receipt(snapshot, policy, source_expected, requests[:-1], source, onward)
            require(verified["inclusion"] == "verified" and verified["current_spend"] == "unspent"
                    and spent["current_spend"] == "spent" and spent["observation_source"] == "included-spending-proof",
                    "exported Merkle receipts must independently verify inclusion and exact re-spend")
            save(out / "onward.receipt.json", onward)
            save(out / "source.receipt.json", source)
            receipts = {"received": verified, "source": spent, "rpc_methods": snapshot.methods}
            imported = import_coin(dave_wallet, policy, recipient_expected, requests)
            require(imported["wallet_import"] == "added", "expected a new independent recipient wallet")
            recipient_wallet = show_coin(dave_wallet, recipient_expected["outpoint"], node=snapshot, receipt=onward)
            source_wallet = show_coin(carol_wallet, source_expected["outpoint"], node=snapshot, receipt=source, spending=onward)
            require(recipient_wallet["spendable_at_selected_tip"] and source_wallet["current_spend"] == "spent"
                    and not source_wallet["spendable_at_selected_tip"], "wallets disagree with the actual onward spend")
            try:
                prepare_payment(carol_wallet, source_expected["outpoint"], next_payment,
                                node=snapshot, receipt=source, spending=onward)
            except ValueError as error:
                require("confirmed, unspent evidence" in str(error), "expected a spent-source rejection")
            else:
                raise ValueError("spent wallet source produced a new signing request")
            save(out / "live-wallets.json", {"prepared_wallet": wallet_run["wallet"], "source_after": source_wallet,
                                              "recipient": recipient_wallet, "spent_source_prepare": "rejected"})
            if cold_wallet is not None:
                cold_wallet.check_consumed()

    require(native_count == 9 and len(stages) == 15 and received is not None, "expected the complete signed budget lifecycle")
    require(receipts is not None, "expected the receipt export and independent reuse")
    require(len(issuance_receipts) == 2 and first_payment_receipt is not None
            and len(management_receipts) == len(management_stages),
            "expected verified receipts for issuance, first payment, freeze and unfreeze")
    result = {"scope": "isolated-regtest-node-admission", "native_preflight_count": native_count,
              "proof_preflight_count": len(stages) - native_count, "stages": stages, "onward_wallet_views": received,
              "mining_satoshis_per_kb": mining_floor, "mined_setup": node.fixture.evidence["transactions"]["setup"],
              "exported_receipts": receipts, "issuance_receipts": issuance_receipts,
              "first_payment_receipt": first_payment_receipt, "management_receipts": management_receipts,
              "wallet_evidence": "live-wallets.json"}
    if cold_wallet is not None:
        result["recursive_wallet"] = "recursive-wallet/summary.json"
    if renewal is not None:
        from demo70_renewal_metrics import measure

        directory = out / "renewal"
        directory.mkdir()
        result["wallet_local_renewal"] = measure(cli, evidence, directory, node, lambda: RegtestPreflight(transport),
                                                 policy, report, *renewal)
        save(directory / "summary.json", result["wallet_local_renewal"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("cli", "evidence", "output"):
        parser.add_argument(f"--{flag}", type=lambda p: Path(p).resolve(), required=True)
    parser.add_argument("--renewal-toolchain", type=lambda p: Path(p).resolve(), help="pinned linker for five fresh renewal hops")
    parser.add_argument("--renewal-snarkjs", type=lambda p: Path(p).resolve(), help="snarkjs for five fresh renewal hops")
    parser.add_argument("--recursive-wallet", type=lambda p: Path(p).resolve(), help="approved wallet verifier and receipts")
    args = parser.parse_args()
    if (args.renewal_toolchain is None) != (args.renewal_snarkjs is None):
        parser.error("provide --renewal-toolchain and --renewal-snarkjs together")
    renewal = (args.renewal_toolchain, args.renewal_snarkjs) if args.renewal_toolchain else None
    try:
        args.output.mkdir()
        result = save(args.output / "summary.json", run(args.cli, args.evidence, args.output, renewal, args.recursive_wallet))
    except subprocess.CalledProcessError as error:
        parser.exit(1, f"deployment CLI failed: {error.stderr}\n")
    except (KeyError, OSError, ValueError) as error:
        parser.exit(1, f"deployment node replay failed: {error}\n")
    print(result)


if __name__ == "__main__":
    main()
