"""Verify modern ABI replay transactions on an isolated Apple Container BSV node.

This checks complete input Scripts against explicit prevouts; it does not prove
chain inclusion, finality, or current UTXO status.
"""
import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from fourthgraph.bsv.transaction import Transaction  # noqa: E402

IMAGE = "docker.io/bitcoinsv/bitcoin-sv@sha256:d96fe4786a00e5fc10bc9e0e76a6006376f9472d4eb74d07e4c1e0d019493d33"
FLAGS = sum(1 << bit for bit in (1, 2, 3, 16, 18, 19, 20, 21))
NODE_ARGS = (
    "-regtest", "-server", "-datadir=/data", "-rpcbind=127.0.0.1", "-disablewallet",
    "-dbcache=64", "-minminingtxfee=0.000005", "-listen=0", "-connect=0", "-dnsseed=0",
    "-discover=0", "-genesisactivationheight=1", "-chronicleactivationheight=2",
    "-excessiveblocksize=1000000000", "-maxstackmemoryusageconsensus=100000000",
    "-maxtxsizepolicy=100000000", "-maxscriptsizepolicy=100000000",
    "-maxstdtxvalidationduration=1000", "-maxnonstdtxvalidationduration=2000", "-printtoconsole",
)


def run(*args, timeout=90):
    return subprocess.run(args, text=True, capture_output=True, check=True, timeout=timeout).stdout.strip()


@contextmanager
def node(data):
    name = "namespace-abi-node-" + uuid4().hex[:12]
    try:
        run("container", "run", "--platform", "linux/amd64", "--cpus", "2", "--memory", "1G",
            "--detach", "--name", name, "--network", "none", "--volume", f"{data}:/data",
            "--entrypoint", "/usr/local/bin/bitcoind", IMAGE, *NODE_ARGS)

        def rpc(method, *args):
            return run("container", "exec", name, "bitcoin-cli", "-regtest", "-datadir=/data",
                       method, *(str(x) for x in args))

        # The explicit ID permits bounded stdin RPCs for large witness tests.
        rpc.container_id = name
        deadline = time.monotonic() + 60
        while True:
            try:
                info = json.loads(rpc("getblockchaininfo"))
                break
            except subprocess.CalledProcessError as error:
                if time.monotonic() >= deadline:
                    logs = subprocess.run(["container", "logs", name], capture_output=True, text=True)
                    raise RuntimeError(f"node startup timed out: {logs.stdout[-2000:]} {logs.stderr[-1000:]}") from error
                time.sleep(0.25)
        if info["chain"] != "regtest":
            raise ValueError("expected an isolated regtest")
        version = run("container", "exec", name, "bitcoind", "--version").splitlines()[0]
        if json.loads(rpc("getnetworkinfo"))["version"] != 101020300:
            raise ValueError("expected BSV Node 1.2.3")
        yield rpc, version
    finally:
        for action in ("stop", "delete"):
            try:
                subprocess.run(["container", action, name], capture_output=True, timeout=90)
            except (OSError, subprocess.TimeoutExpired):
                pass


def verify(replay_path, fixture_path, lease_replay_path=None):
    raw_replay, raw_fixture = replay_path.read_bytes(), fixture_path.read_bytes()
    replay, fixture = json.loads(raw_replay), json.loads(raw_fixture)
    if replay.get("status") != "pass" or fixture.get("schema") != "yns.lease-lifecycle-regtest/1":
        raise ValueError("expected a passing modern replay and the paired Lease regtest fixture")
    checked = replay["checked"]
    if len(checked) != 3 or [x["operation"] for x in checked] != ["bid", "bid", "settle"]:
        raise ValueError("expected BID, BID, SETTLE modern replay cases")
    entries = fixture["accepted"]
    parents = {}
    for row in entries.values():
        tx = Transaction.parse(bytes.fromhex(row["transaction_hex"]))
        if tx.txid() != row["txid"]:
            raise ValueError("fixture transaction ID does not match its bytes")
        parents[tx.txid()] = (tx, row["height"])
    raw_lease = lease_replay_path.read_bytes() if lease_replay_path else None
    lease = json.loads(raw_lease) if raw_lease is not None else None
    if lease is not None and (lease.get("status") != "pass" or
                              [item.get("name") for item in lease.get("cases", [])] != ["update", "transfer", "renew"]):
        raise ValueError("expected the three passing synthetic Lease cases")
    cases = []
    with TemporaryDirectory(prefix="namespace-abi-node-") as data:
        with node(Path(data).resolve()) as (rpc, version):
            def evaluate(label, tx, prevouts, funding_index, source):
                if len(prevouts) != len(tx.inputs):
                    raise ValueError(f"{label}: each input needs a previous transaction and height")
                variants = [("modern", tx)]
                if funding_index is not None:
                    variants.append(("without_funding_signature", tx.with_script(funding_index, b"")))
                for variant, candidate in variants:
                    inputs = []
                    for index, (item, (parent, height)) in enumerate(zip(candidate.inputs, prevouts, strict=True)):
                        if item.txid != parent.txid_wire() or not 0 <= item.vout < len(parent.outputs):
                            raise ValueError(f"{label}: parent does not match input {index}")
                        if type(height) is not int or height < 2:
                            raise ValueError(f"{label}: fixture prevout must be post-activation")
                        previous = parent.outputs[item.vout]
                        inputs.append({"tx": candidate.serialize().hex(), "n": index, "flags": FLAGS,
                                       "reportflags": True, "txo": {"lock": previous.script.hex(),
                                       "value": previous.value, "height": height}})
                    outcome = json.loads(rpc("verifyscript", json.dumps(inputs, separators=(",", ":")), "false", 5000))
                    expected = ["ok"] * len(inputs)
                    if variant != "modern":
                        expected[funding_index] = "error"
                    ok = (len(outcome) == len(inputs) and
                          all(item.get("flags") == FLAGS for item in outcome) and
                          [item.get("result") for item in outcome] == expected)
                    cases.append({"case": label, "source": source, "variant": variant, "txid": candidate.txid(),
                                  "transaction_bytes": len(candidate.serialize()), "expected": expected,
                                  "inputs": outcome, "passed": ok})

            for label, row in zip(("bid_one", "bid_two", "settle"), checked, strict=True):
                tx = Transaction.parse(bytes.fromhex(row["transaction_hex"]))
                archived = parents[entries[label]["txid"]][0]
                if tx.serialize() != archived.serialize() or tx.txid() != row["txid"]:
                    raise ValueError(f"modern {label} differs from archived transaction")
                prevouts = [parents[item.txid[::-1].hex()] for item in tx.inputs]
                evaluate(label, tx, prevouts, None if label == "settle" else 2, "archived_regtest")
            if lease is not None:
                for row in lease["cases"]:
                    tx = Transaction.parse(bytes.fromhex(row["transaction_hex"]))
                    if tx.txid() != row["txid"]:
                        raise ValueError(f"{row['name']}: Lease txid differs from bytes")
                    if type(row["spend_height"]) is not int or row["spend_height"] < 2:
                        raise ValueError(f"{row['name']}: Lease spend must be post-activation")
                    parent_tx = [Transaction.parse(bytes.fromhex(raw)) for raw in row["parents"]]
                    heights = row["utxo_heights"]
                    if len(parent_tx) != len(heights):
                        raise ValueError(f"{row['name']}: parent heights differ in count")
                    evaluate(row["name"], tx, list(zip(parent_tx, heights, strict=True)), 1, "synthetic_lease")
    return {"status": "pass" if all(case["passed"] for case in cases) else "fail",
            "scope": "isolated regtest verifyscript of modern ABI transactions with explicit archived or synthetic prevouts; no confirmation or UTXO check",
            "node": version, "image": IMAGE, "node_arguments": list(NODE_ARGS), "network": "none",
            "flags": FLAGS, "replay_sha256": sha256(raw_replay).hexdigest(),
            "fixture_sha256": sha256(raw_fixture).hexdigest(),
            "lease_replay_sha256": sha256(raw_lease).hexdigest() if raw_lease is not None else None, "cases": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay", required=True, type=Path)
    parser.add_argument("--fixture", required=True, type=Path)
    parser.add_argument("--lease-replay", type=Path, help="optional synthetic modern Lease replay report")
    args = parser.parse_args()
    try:
        report = verify(args.replay, args.fixture, args.lease_replay)
    except (OSError, ValueError, KeyError, IndexError, RuntimeError, subprocess.SubprocessError) as error:
        report = {"status": "error", "error": str(error)}
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
