"""Read operator requests and run SPV Token tools from one entry point."""

import argparse
import json
from pathlib import Path
from sqlite3 import Error as SQLiteError
import sys
from tempfile import TemporaryDirectory
from urllib.error import URLError

from foundry_receipt import receipt_result
from lifecycle import ACTIONS, Prepared, expected_output, integer, parse_policy, wire
from shared.benchmark_validation import CONTEXT_PIN, chain_metadata
from spv_payment import RegtestHeaderChain, read_packet


def read(path):
    with path.open(encoding="utf-8") as source:
        return json.load(source)


def write(path, value):
    text = json.dumps(value, indent=2, sort_keys=True) + "\n"
    if path is None:
        sys.stdout.write(text)
    else:
        with path.open("x", encoding="utf-8") as output:
            output.write(text)


def live_wallet_arguments(args):
    if args.recursive_approval:
        if args.receipt or args.spending_proof:
            raise ValueError("the recursive wallet uses its stored receipt and inclusion opening")
        endpoint, cookie, checkpoint = args.rpc_url, args.cookie, args.checkpoint
        if not any((endpoint, cookie, checkpoint)):
            return {}
        if not all((endpoint, cookie, checkpoint)) or args.chain_view or getattr(args, "offline_preview", False):
            raise ValueError("live recursive wallet checks require one RPC URL, cookie and locally selected checkpoint")
        from testnet_rpc import SelectedNode

        return {"node": SelectedNode(endpoint, cookie, read(checkpoint), network="regtest")}
    inputs = args.receipt, args.checkpoint, args.rpc_url, args.cookie
    if not any(inputs) and args.spending_proof is None:
        return {}
    if args.chain_view or getattr(args, "offline_preview", False) or not all(inputs):
        raise ValueError("live wallet verification requires the receipt, checkpoint, RPC URL and cookie as its only chain source")
    from testnet_rpc import TestnetNode

    node = TestnetNode(args.rpc_url, args.cookie, read(args.checkpoint))
    return {"node": node, "receipt": read(args.receipt),
            "spending": read(args.spending_proof) if args.spending_proof else None}


def pinned_engine():
    version = chain_metadata()
    if version["commit"] != CONTEXT_PIN:
        raise ValueError("install the pinned chain-gang build in shared/requirements-chronicle.txt")
    return version


def receive(config, expectation, chain, packet):
    if packet["network"] != config["network"]:
        raise ValueError("receipt and policy must name the same network")
    policy = parse_policy(config)
    payment = read_packet(chain, packet["payment"])
    parents = tuple(read_packet(chain, p) for p in packet["parents"])
    outpoint = expectation["outpoint"].split(":")
    if len(outpoint) != 2 or not outpoint[1].isascii() or not outpoint[1].isdecimal():
        raise ValueError("expected a txid:vout receipt")
    txid, vout = wire(outpoint[0], 32)[::-1], integer(int(outpoint[1]), maximum=(1 << 32) - 1)
    return policy.receive(chain, payment, parents, txid, vout, expected_output(policy, expectation),
                          activation_height=integer(config["chronicle_activation_height"], maximum=(1 << 32) - 1))


def verify(config, expectation, headers, packet):
    if config["network"] != "regtest" or headers["network"] != "regtest":
        raise ValueError("portable header-chain receipt verification requires the regtest profile")
    chain = RegtestHeaderChain(tuple(wire(header, 80) for header in headers["headers"]))
    received = receive(config, expectation, chain, packet)
    return receipt_result(received, "caller-selected-regtest-headers")


def action_arguments(parser):
    parser.add_argument("action", choices=(*ACTIONS, "merge", "fund"))
    parser.add_argument("--policy", type=Path, required=True)
    parser.add_argument("--intent", type=Path, required=True)
    parser.add_argument("--output", type=Path)


def run_demo(archive, *, rebuild=False, export=None):
    from lifecycle_archive import replay_results

    result = {"profile": "two-slot-lifecycle", "network": "regtest", "engine": pinned_engine(),
              "actions": {name: receipt_result(payment, "archived-regtest")
                          for name, payment in replay_results(archive)}}
    if not rebuild and export is None:
        return result
    from archive_operations import ArchiveOperations

    operations = ArchiveOperations(archive)
    material = {}
    for name, row in result["actions"].items():
        action, request, signatures, context, proof, original = operations.request(name)
        prepared = Prepared.build(operations.policy, action, request)
        transaction = prepared.assemble(operations.policy, signatures, proof, proof["public_signals"], context)
        if transaction.serialize() != original.serialize():
            raise ValueError(f"rebuilt {name} differs from archived signed bytes")
        row["reassembled_archived_transaction"] = True
        if export is not None:
            headers, packet, expectation = operations.receipt_inputs(name, action, request, original,
                                                                      prepared.policy.digest)
            material[name] = {"intent": request, "proof": proof, "signatures": signatures, "context": context,
                              "headers": headers, "receipt": packet, "expect": expectation, "action": action}
    if export is not None:
        with TemporaryDirectory(prefix=".spv-token-demo-", dir=export.parent) as temporary:
            staging = Path(temporary) / "demo"
            staging.mkdir()
            write(staging / "policy.json", operations.policy)
            for name, files in material.items():
                target = staging / name
                target.mkdir()
                for label, data in files.items():
                    write(target / f"{label}.json", data)
            export.mkdir()  # Reserve a new destination and never overwrite an existing delivery.
            try:
                staging.rename(export)
            except OSError:
                export.rmdir()
                raise
    return result


def main(project):
    parser = argparse.ArgumentParser(prog="spv-token", description="BSV SPV Token lifecycle tooling")
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare", help="build an unsigned transaction and portable signing and proving requests")
    action_arguments(prepare)
    assemble = commands.add_parser("assemble", help="assemble and validate a transaction with external approvals and proof")
    action_arguments(assemble)
    assemble.add_argument("--signatures", type=Path, required=True)
    assemble.add_argument("--proof", type=Path, help="required for proof-backed operations")
    assemble.add_argument("--public-signals", type=Path, help="snarkjs public.json if signals are separate from the proof")
    assemble.add_argument("--context", type=Path, required=True)
    check = commands.add_parser("verify", help="verify an exact receipt against local regtest headers or a testnet node")
    for flag in ("policy", "expect", "receipt"):
        check.add_argument(f"--{flag}", type=Path, required=True)
    chain_source = check.add_mutually_exclusive_group(required=True)
    chain_source.add_argument("--headers", type=Path)
    chain_source.add_argument("--checkpoint", type=Path)
    check.add_argument("--rpc-url")
    check.add_argument("--cookie", type=Path)
    check.add_argument("--output", type=Path)
    lineage = commands.add_parser("verify-lineage", help="replay issued Demo-70 proofs and both parents of a merge")
    for flag in ("policy", "expect"):
        lineage.add_argument(f"--{flag}", type=Path, required=True)
    lineage.add_argument("--spend-request", type=Path, action="append", required=True, help="repeat with each parent before its spend")
    lineage.add_argument("--receipt", type=Path, help="managed token inclusion proof on the configured testnet node")
    lineage.add_argument("--spending-proof", type=Path, help="optional inclusion proof of the exact output's spender")
    lineage.add_argument("--checkpoint", type=Path)
    lineage.add_argument("--rpc-url")
    lineage.add_argument("--cookie", type=Path)
    lineage.add_argument("--chain-view", type=Path, help="independently selected local regtest inclusion evidence")
    lineage.add_argument("--output", type=Path)
    wallet = commands.add_parser("wallet", help="store, restore and spend from exact verified token receipts")
    wallet_commands = wallet.add_subparsers(dest="wallet_command", required=True)
    store = wallet_commands.add_parser("import", help="verify and store one Demo-70 token receipt")
    for flag in ("policy", "expect"):
        store.add_argument(f"--{flag}", type=Path, required=True)
    store.add_argument("--spend-request", type=Path, action="append", required=True, help="repeat with each parent before its spend")
    recursive = wallet_commands.add_parser("import-recursive", help="verify a portable Demo-70 receipt")
    for flag in ("policy", "expect", "proof", "inclusion", "checkpoint", "recursive-approval", "recursive-verifier"):
        recursive.add_argument(f"--{flag}", type=Path, required=True)
    checkpoint = wallet_commands.add_parser("checkpoint", help="retain a verified exact outpoint in this wallet")
    renew = wallet_commands.add_parser("renew", help="verify a direct successor from this wallet's parent checkpoints")
    for flag in ("policy", "expect", "spend-request"):
        renew.add_argument(f"--{flag}", type=Path, required=True)
    show = wallet_commands.add_parser("show", help="restore a token receipt and display separate chain evidence")
    onward = wallet_commands.add_parser("prepare", help="prepare a payment from the restored token outpoint")
    for operation in (store, recursive, checkpoint, renew, show, onward):
        operation.add_argument("--db", type=Path, required=True)
        operation.add_argument("--output", type=Path)
    for operation in (checkpoint, show, onward):
        operation.add_argument("--outpoint", required=True)
    show_source = show.add_mutually_exclusive_group()
    show_source.add_argument("--chain-view", type=Path)
    show_source.add_argument("--receipt", type=Path, help="inclusion receipt for the configured Testnet node")
    source = onward.add_mutually_exclusive_group()
    source.add_argument("--chain-view", type=Path)
    source.add_argument("--receipt", type=Path, help="inclusion receipt for the configured Testnet node")
    source.add_argument("--offline-preview", action="store_true")
    for operation in (show, onward):
        for flag in ("checkpoint", "cookie", "spending-proof", "recursive-approval", "recursive-verifier"):
            operation.add_argument(f"--{flag}", type=Path)
        operation.add_argument("--rpc-url")
    onward.add_argument("--intent", type=Path, required=True)
    onward.add_argument("--token-parent", type=Path, help="binary signed token transaction for a recursive receipt")
    demo = commands.add_parser("demo", help="replay the archived nine-action Two-Slot lifecycle")
    demo.add_argument("--archive", type=Path, default=project / "fixtures/two-slot-lifecycle-regtest")
    demo.add_argument("--rebuild", action="store_true", help="reassemble all nine transactions with archived proofs")
    demo.add_argument("--export", type=Path, help="rebuild and export operator inputs to a new directory")
    demo.add_argument("--output", type=Path)
    from testnet_desktop import add_arguments as desktop_arguments

    desktop_arguments(commands.add_parser("testnet-desktop", help="preview one Charter demo with BSV Desktop"))
    preflight = commands.add_parser("testnet-preflight", help="check a pinned BSV testnet header or a local node")
    preflight.add_argument("--rpc-url")
    preflight.add_argument("--cookie", type=Path)
    preflight.add_argument("--checkpoint", type=Path, required=True)
    preflight.add_argument("--probe", type=Path, help="verify a saved transaction probe or TSC snapshot")
    preflight.add_argument("--outpoint", help="require this exact txid:vout in the local checkpoint probe")
    preflight.add_argument("--node-policy", action="store_true", help="report the selected node's fee and validation settings")
    preflight.add_argument("--script-probe", type=Path, help="check archived Scripts and fees without live funding")
    preflight.add_argument("--output", type=Path)
    budget = commands.add_parser("testnet-fee-budget", help="derive funding amounts for a fresh managed demo")
    budget.add_argument("--evidence", type=Path, required=True, help="the mined managed continuation report")
    fee_source = budget.add_mutually_exclusive_group(required=True)
    fee_source.add_argument("--satoshis-per-kb", type=int, help="explicit target fee floor")
    fee_source.add_argument("--preflight", type=Path, help="node preflight report with observed fees")
    budget.add_argument("--size-margin-bytes", type=int, help="byte allowance per measured transaction")
    budget.add_argument("--output", type=Path)
    arcade = commands.add_parser("testnet-arcade", help="inspect saved Testnet Arcade responses or a local EF fixture")
    arcade_commands = arcade.add_subparsers(dest="arcade_command", required=True)
    arcade_policy = arcade_commands.add_parser("policy", help="read a saved Testnet Arcade policy")
    arcade_status = arcade_commands.add_parser("status", help="read a saved Testnet Arcade transaction status")
    arcade_status.add_argument("--txid", required=True)
    arcade_fixture = arcade_commands.add_parser("fixture", help="describe an inert Extended Format transaction")
    for command in (arcade_policy, arcade_status):
        command.add_argument("--snapshot", type=Path, required=True, help="local recorded Arcade response")
    for command in (arcade_policy, arcade_status, arcade_fixture):
        command.add_argument("--output", type=Path)
    receipt = commands.add_parser("testnet-receipt", help="export a mined transaction's Merkle receipt from the Testnet node")
    receipt.add_argument("--rpc-url", required=True)
    receipt.add_argument("--txid", required=True)
    receipt.add_argument("--height", type=int, help="confirmed block height if the node cannot look up the transaction")
    for flag in ("cookie", "checkpoint"):
        receipt.add_argument(f"--{flag}", type=Path, required=True)
    receipt.add_argument("--signed", type=Path, help="assembled transaction bytes for export without a node transaction lookup")
    receipt.add_argument("--output", type=Path)
    submit = commands.add_parser("testnet-submit", help="submit an already assembled spend to the configured testnet node")
    submit.add_argument("--rpc-url", required=True)
    for flag in ("cookie", "checkpoint", "policy", "signed"):
        submit.add_argument(f"--{flag}", type=Path, required=True)
    submit.add_argument("--check-only", action="store_true", help="check managed funding and node Scripts without submission")
    submit.add_argument("--output", type=Path)
    args = parser.parse_args()
    status = 0
    try:
        if args.command in {"prepare", "assemble"}:
            from managed_issuance import DeploymentPrepared
            from managed_lifecycle import ManagedPrepared
            from merge_operation import MergePrepared
            from proof_lineage import POLICY_SCHEMA as LINEAGE_POLICY_SCHEMA

            config = read(args.policy)
            operation = ManagedPrepared if config["schema"] == LINEAGE_POLICY_SCHEMA else Prepared
            if args.action == "merge":
                operation = MergePrepared
            if args.action == "fund" or (args.action == "issue" and config["schema"] == LINEAGE_POLICY_SCHEMA):
                operation = DeploymentPrepared
            intent = read(args.intent)
            prepared = operation.build(config, args.action, intent)
            if args.command == "prepare":
                result = {"signing": prepared.signer_request(), "proving": prepared.proving_request()}
            else:
                engine = pinned_engine()
                if getattr(prepared, "requires_proof", True):
                    if args.proof is None:
                        raise ValueError("this operation requires --proof")
                    proof = read(args.proof)
                    signals = read(args.public_signals) if args.public_signals else proof["public_signals"]
                elif args.proof or args.public_signals:
                    raise ValueError("native funding and issuance use only the external signature and context")
                else:
                    proof = signals = None
                transaction = prepared.assemble(config, read(args.signatures), proof, signals, read(args.context))
                result = {"txid": transaction.txid(), "signed_transaction": transaction.serialize().hex(),
                          "network": config["network"], "script": "verified", "engine": engine,
                          "policy_digest": prepared.policy_digest.hex(),
                          "inclusion": "unchecked", "current_spend": "unknown"}
                if isinstance(prepared, DeploymentPrepared):
                    result["deployment"] = {"action": args.action, "intent": intent}
        elif args.command == "verify":
            engine = pinned_engine()
            config, expectation, packet = read(args.policy), read(args.expect), read(args.receipt)
            if args.headers is not None:
                if args.rpc_url or args.cookie:
                    raise ValueError("RPC options require a testnet checkpoint")
                result = verify(config, expectation, read(args.headers), packet)
            else:
                from testnet_rpc import AdoptedTestnetHeaders, TestnetNode

                if config["network"] != "testnet" or not args.rpc_url or not args.cookie:
                    raise ValueError("provide the testnet policy, RPC URL and cookie with the checkpoint")
                node = TestnetNode(args.rpc_url, args.cookie, read(args.checkpoint))
                chain = AdoptedTestnetHeaders(node)
                payment = receive(config, expectation, chain, packet)
                vout = int.from_bytes(payment.outpoint[32:], "little")
                observed = node.observe(payment.transaction, vout)
                chain.ensure_snapshot()
                result = {**node.report(), **receipt_result(payment, "validating-testnet-node"),
                          "current_spend": observed}
            result["engine"] = engine
        elif args.command == "verify-lineage":
            from proof_lineage import verify_lineage

            engine = pinned_engine()
            config = read(args.policy)
            expected = read(args.expect)
            requests = [read(path) for path in args.spend_request]
            node_arguments = args.receipt, args.checkpoint, args.rpc_url, args.cookie
            if args.chain_view and (any(node_arguments) or args.spending_proof):
                raise ValueError("select either a regtest view or live testnet receipt verification")
            if all(node_arguments):
                from managed_testnet import live_receipt
                from testnet_rpc import TestnetNode

                node = TestnetNode(args.rpc_url, args.cookie, read(args.checkpoint))
                spending = read(args.spending_proof) if args.spending_proof else None
                result = live_receipt(node, config, expected, requests, read(args.receipt), spending)
            elif any(node_arguments) or args.spending_proof:
                raise ValueError("live lineage verification requires the receipt, checkpoint, RPC URL and cookie")
            else:
                result = verify_lineage(config, expected, requests)
                if args.chain_view:
                    from wallet_store import chain_status

                    result["network"] = config["network"]
                    result.update(chain_status(result, read(args.chain_view)))
                    if result["confirmation"] != "threshold_met" or not result["replay_height_matches_inclusion"]:
                        status = 1
            result["engine"] = engine
        elif args.command == "wallet":
            from wallet_store import checkpoint_coin, import_coin, import_recursive_coin, prepare_payment, renew_coin, show_coin

            engine = pinned_engine()
            if args.wallet_command == "import":
                result = import_coin(args.db, read(args.policy), read(args.expect), [read(p) for p in args.spend_request])
            elif args.wallet_command == "import-recursive":
                from recursive_receipt import proof_data

                evidence = {"proof": proof_data(args.proof), "inclusion": read(args.inclusion), "checkpoint": read(args.checkpoint)}
                result = import_recursive_coin(args.db, read(args.policy), read(args.expect), evidence,
                                               read(args.recursive_approval), args.recursive_verifier)
                result.update(inclusion="verified", confirmations=None, current_spend="unknown")
            elif args.wallet_command == "checkpoint":
                result = checkpoint_coin(args.db, args.outpoint)
            elif args.wallet_command == "renew":
                result = renew_coin(args.db, read(args.policy), read(args.expect), read(args.spend_request))
            else:
                if bool(args.recursive_approval) != bool(args.recursive_verifier):
                    raise ValueError("provide both the recursive verifier and its local approval")
                backend = {"approval": read(args.recursive_approval), "verifier": args.recursive_verifier} if args.recursive_approval else {}
                view = read(args.chain_view) if args.chain_view else None
                live = live_wallet_arguments(args)
                if args.wallet_command == "show":
                    result = show_coin(args.db, args.outpoint, view, **live, **backend)
                else:
                    result = prepare_payment(args.db, args.outpoint, read(args.intent), view=view,
                                             offline_preview=args.offline_preview,
                                             token_parent=args.token_parent.read_bytes() if args.token_parent else None,
                                             **live, **backend)
            result["engine"] = engine
        elif args.command == "demo":
            result = run_demo(args.archive, rebuild=args.rebuild, export=args.export)
        elif args.command == "testnet-desktop":
            from testnet_desktop import run_command as desktop_command

            result = desktop_command(args, project)
        elif args.command == "testnet-preflight":
            from testnet_rpc import TSC_SNAPSHOT_SCHEMA, preflight_checkpoint, preflight_report

            if args.outpoint is not None and (args.probe is None or args.rpc_url is not None or args.cookie is not None):
                raise ValueError("--outpoint requires a local checkpoint and probe without RPC options")
            checkpoint = read(args.checkpoint)
            probe = read(args.probe) if args.probe else None
            if (isinstance(probe, dict) and probe.get("schema") == TSC_SNAPSHOT_SCHEMA
                    and (args.rpc_url is not None or args.cookie is not None)):
                raise ValueError("saved TSC snapshots require a local checkpoint without RPC options")
            if args.rpc_url is not None and args.cookie is not None:
                result = preflight_report(args.rpc_url, args.cookie, checkpoint, probe, node_policy=args.node_policy,
                                          script_probe=read(args.script_probe) if args.script_probe else None)
                if args.script_probe and any(row["node_script"] != "verified" or row["meets_sampled_relay_floor"] is False
                                             or row["meets_sampled_mining_floor"] is False
                                             for row in result["script_probe"]["transactions"]):
                    status = 1
            elif args.node_policy or args.script_probe:
                raise ValueError("node policy and Script probes require both the Testnet RPC URL and cookie")
            elif args.rpc_url is None and args.cookie is None and probe is not None:
                result = preflight_checkpoint(checkpoint, probe, outpoint=args.outpoint)
            else:
                raise ValueError("provide both the RPC URL and cookie or a transaction probe at the checkpoint")
        elif args.command == "testnet-fee-budget":
            from testnet_fee_budget import DEFAULT_MARGIN_BYTES, build_budget, sampled_fee_floor

            rate = sampled_fee_floor(read(args.preflight)) if args.preflight is not None else args.satoshis_per_kb
            margin = args.size_margin_bytes if args.size_margin_bytes is not None else DEFAULT_MARGIN_BYTES
            result = build_budget(read(args.evidence), rate, margin)
        elif args.command == "testnet-arcade":
            import testnet_arcade

            if args.arcade_command == "fixture":
                result = testnet_arcade.describe_fixture()
            else:
                snapshot = read(args.snapshot)
                result = (testnet_arcade.policy(snapshot) if args.arcade_command == "policy"
                          else testnet_arcade.status(args.txid, snapshot))
                status = int(result["outcome"] != "reported")
        elif args.command == "testnet-receipt":
            from testnet_rpc import TestnetNode, export_probe

            node = TestnetNode(args.rpc_url, args.cookie, read(args.checkpoint))
            raw = wire(read(args.signed)["signed_transaction"]) if args.signed else None
            result = export_probe(node, args.txid, height=args.height, raw=raw)
        else:
            from managed_testnet import submit_managed
            from proof_lineage import POLICY_SCHEMA as LINEAGE_POLICY_SCHEMA
            from testnet_rpc import TestnetNode

            config = read(args.policy)
            if config["network"] != "testnet":
                raise ValueError("submission requires an explicitly configured testnet policy")
            signed = read(args.signed)
            if config["schema"] == LINEAGE_POLICY_SCHEMA:
                node = TestnetNode(args.rpc_url, args.cookie, read(args.checkpoint))
                result = submit_managed(node, config, signed, check_only=args.check_only)
                if args.check_only and (result["node_script"] in ("rejected", "timeout")
                                        or result.get("meets_observed_fee_floor") is False):
                    status = 1
            elif args.check_only:
                raise ValueError("node Script precheck requires a managed Demo-70 policy")
            else:
                policy = parse_policy(config)
                node = TestnetNode(args.rpc_url, args.cookie, read(args.checkpoint))
                result = node.submit(policy, signed)
        write(args.output, result)
    except (OSError, URLError, KeyError, IndexError, TypeError, ValueError, RuntimeError, SQLiteError) as error:
        print(f"spv-token: {error}", file=sys.stderr)
        return 1
    return status
