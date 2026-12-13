"""Replay the pinned four-input requests through default BSV Node verifyscript."""

import argparse
import json
from pathlib import Path
import subprocess
from time import perf_counter, sleep
from uuid import uuid4

from fourthgraph.benchmark.validation import NODE_FLAGS
from fourthgraph.bsv.differential import node_script_valid
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA
from fourthgraph.bsv.transaction import Transaction
from fourthgraph.workflow.project_contract import checked_file

from four_input_package import PROJECT, require, write


IMAGE = "docker.io/bitcoinsv/bitcoin-sv@sha256:d96fe4786a00e5fc10bc9e0e76a6006376f9472d4eb74d07e4c1e0d019493d33"
RECEIPT = PROJECT / "reference/evidence/four-input-v1/four-input-v1-shared-replay.json"
START_NODE = """
mkdir -m 700 /tmp/4thgraph-regtest
exec /usr/local/bin/bitcoind -regtest -server -conf=/dev/null -datadir=/tmp/4thgraph-regtest \
  -rpcbind=127.0.0.1 -rpcallowip=127.0.0.1 -rpcport=19452 -disablewallet \
  -listen=0 -connect=0 -dnsseed=0 -discover=0 -printtoconsole \
  -excessiveblocksize=2000000 -maxstackmemoryusageconsensus=100000000 -minminingtxfee=0.000005
"""


def node_inputs(directory, receipt):
    context = receipt["context"]
    require(context["activation_height"] <= context["utxo_heights"][0] <= context["spend_height"],
            "this replay requires Chronicle at creation and spend")
    for name, row in receipt["cases"].items():
        request = json.loads(checked_file(directory, row["request"]).read_bytes())
        require(request["schema"] == REQUEST_SCHEMA and all(request[k] == v for k, v in context.items()),
                f"{name}: the retained request context differs")
        spend = Transaction.parse(bytes.fromhex(request["transaction_hex"]))
        parent_raw, = request["parents"]
        parent = Transaction.parse(bytes.fromhex(parent_raw))
        txin, = spend.inputs
        require(txin.txid == parent.txid_wire() and spend.txid() == row["txid"],
                f"{name}: the retained prevout or transaction differs")
        prevout = parent.outputs[txin.vout]
        payload = {"tx": request["transaction_hex"], "n": 0, "flags": NODE_FLAGS, "reportflags": True,
                   "txo": {"lock": prevout.script.hex(), "value": prevout.value}}
        yield name, payload, row["request"], row["engine_results"]["0.14.0"]["status"]


def node_rpc(name, method, payload=None):
    command = [
        "container", "exec", "-i", name, "/usr/local/bin/bitcoin-cli", "-regtest", "-conf=/dev/null",
        "-datadir=/tmp/4thgraph-regtest", "-rpcconnect=127.0.0.1", "-rpcport=19452", "-rpcclienttimeout=15",
    ]
    if payload is not None:
        command.append("-stdin")
    result = subprocess.run([*command, method], input=payload, capture_output=True, text=True, timeout=20)
    if result.returncode:
        raise ValueError(f"{method}: {result.stderr.strip()}")
    return json.loads(result.stdout)


def node_state(name):
    return {"height": node_rpc(name, "getblockcount"), "peers": node_rpc(name, "getconnectioncount"),
            "mempool": node_rpc(name, "getrawmempool")}


def run(directory):
    receipt = json.loads(RECEIPT.read_bytes())
    cases = list(node_inputs(directory, receipt))
    subprocess.run(["container", "image", "inspect", IMAGE], check=True, stdout=subprocess.DEVNULL, timeout=10)
    name = f"4thg-bls381-node-{uuid4().hex[:12]}"
    try:
        subprocess.run([
            "container", "run", "--platform", "linux/amd64", "--cpus", "2", "--memory", "1G",
            "--detach", "--name", name, "--network", "none", "--no-dns", "--entrypoint", "/bin/sh",
            IMAGE, "-ec", START_NODE,
        ], check=True, stdout=subprocess.DEVNULL, timeout=40)
        deadline = perf_counter() + 15
        while True:
            try:
                chain = node_rpc(name, "getblockchaininfo")["chain"]
                break
            except ValueError:
                if perf_counter() >= deadline:
                    raise
                sleep(0.3)
        version = node_rpc(name, "getnetworkinfo")["version"]
        require(chain == "regtest" and version == 101020300, "expected BSV Node 1.2.3 regtest")
        empty = {"height": 0, "peers": 0, "mempool": []}
        before = node_state(name)
        require(before == empty, "expected an empty, peerless regtest")
        settings = node_rpc(name, "getsettings")
        policy = {key: value for key, value in settings.items()
                  if any(part in key.lower() for part in ("validationduration", "validationclock", "sizepolicy"))}
        rows = {}
        for case, payload, request, expected in cases:
            start = perf_counter()
            response = node_rpc(name, "verifyscript", json.dumps([payload]) + "\n")
            elapsed = round(1000 * (perf_counter() - start), 3)
            row, = response
            require(row.get("flags") == NODE_FLAGS, f"{case}: Node did not use the pinned Chronicle flags")
            if row.get("result") == "timeout":
                verdict = "undecided"
            else:
                try:
                    verdict = "accepted" if node_script_valid({"result": response}, NODE_FLAGS) else "rejected"
                except AssertionError:
                    verdict = "node_error"
            rows[case] = {"request": request, "expected": expected, "node": row, "verdict": verdict,
                          "rpc_subprocess_wall_ms": elapsed}
        after = node_state(name)
        require(after == empty, "isolated node state changed")
        return {"image": IMAGE, "version": version, "chain": chain, "flags": NODE_FLAGS,
                "policy": policy, "rpc_timeout": "default", "before": before, "after": after,
                "cases": rows, "admission": "not_run", "mining": "not_run"}
    finally:
        try:
            subprocess.run(["container", "stop", name], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=15)
        finally:
            subprocess.run(["container", "delete", name], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=15)


def exit_code(cases):
    if any(row["verdict"] not in (row["expected"], "undecided") for row in cases.values()):
        return 1
    return 3 if any(row["verdict"] == "undecided" for row in cases.values()) else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shared-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        args.output.mkdir()
        report = run(args.shared_dir.resolve())
        path = args.output / "node-replay.json"
        write(path, report)
        print(path)
    except (AssertionError, KeyError, OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"four-input Node replay failed: {error}\n")
    return exit_code(report["cases"])


if __name__ == "__main__":
    raise SystemExit(main())
