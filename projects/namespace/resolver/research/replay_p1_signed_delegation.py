#!/usr/bin/env python3
"""Mine a signed pay.mo fixture rooted in the retained P1 mo delivery."""

from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "fourthgraph" / "namespace"), str(ROOT / "python")]

from bsv_direct_lookup import DIRECT_RULES
from bsv_zone_io import decode, json_bytes, read_bounded
from research.live_direct_reorg_fixture import _stdin_rpc
from research.replay_direct_auction_matrix import VIEW_SCHEMA
from yns_direct_fixed_source import DIRECT_FIXED_REVISION


SETTLE = "f08234c2f732012f241673cdf3892b03aa4f23cfaacefffd4c53995881417e8a"
STEPS = ("root", "path_m", "path_mo", "open", "settle")


def _archive():
    directory = Path(os.environ["YNS_COMPACT_MATRIX"]) / "1"
    view_raw = read_bounded(directory / "view.json", 1024 * 1024)
    if sha256(view_raw).hexdigest() != os.environ["YNS_COMPACT_P1_VIEW_SHA256"]:
        raise ValueError("P1 view archive digest differs")
    source = decode(view_raw)
    if source["schema"] != VIEW_SCHEMA or source["views"]["settlement"]["height"] != 112:
        raise ValueError("expected the approved P1 matrix view")
    raw = read_bounded(directory / "events.ndjson", 1024 * 1024)
    if sha256(raw).hexdigest() != os.environ["YNS_COMPACT_P1_EVENTS_SHA256"]:
        raise ValueError("P1 event archive digest differs")
    events = [decode(row) for row in raw.splitlines()]
    if tuple(event["operation"] for event in events) != STEPS:
        raise ValueError("expected a P1 matrix without BID")
    funding = bytes.fromhex(read_bounded(directory / "funding-coinbase.hex", 4096).decode("ascii"))
    return source, {event["operation"]: bytes.fromhex(event["transaction_hex"]) for event in events}, funding


def _native(checkout, directory):
    reference = checkout / "projects" / "namespace" / "reference"
    sys.path.insert(0, str(reference))
    from namespace_project._fixture import _key
    from namespace_project.direct_fixed_bid import tx
    from namespace_project.direct_fixed_evidence import confirmed_event
    from namespace_project.direct_fixed_lease import lease_state
    from verify_direct_fixed_delivery_node import (
        Delivery, PROFILE, compile_path, compile_source, free_output, mine, regtest_address,
    )
    from verify_direct_fixed_lifecycle_node import confirm_transition
    from verify_node import node
    import verify_direct_fixed_delegation_node as delegation

    source, raw, funding = _archive()
    transactions = {step: tx.Transaction.parse(body) for step, body in raw.items()}
    root, settled = transactions["root"], transactions["settle"]
    if (source["root_outpoint"] != {"txid": root.txid(), "vout": 0}
            or settled.txid() != SETTLE or root.inputs[0].txid != tx.Transaction.parse(funding).txid_wire()):
        raise ValueError("P1 matrix does not use the expected root, funding and SETTLE")
    params = decode(PROFILE.read_bytes())
    policy = compile_source(bytes.fromhex(params["chain_id"]), tuple(map(bytes.fromhex, params["prefix_payees"])),
                            price_floor=params["price_floor"])
    path = compile_path(free_output(policy))
    state = lease_state(policy, settled.outputs[0])
    if state.owner != _key(5)[2]:
        raise ValueError("P1 settlement owner differs from the approved fixture signer")

    def replay_parent(rpc, version, *, winner_zone_root, events, wasm_auction=None):
        if wasm_auction is not None or winner_zone_root != state.zone or rpc("getblockhash", 0) != source["genesis"]:
            raise ValueError("delegation fixture requires the original P1 parent Zone and genesis")
        address = regtest_address(_key(1)[2])
        checkpoint = {"block_hash": mine(rpc, address, 101), "height": 101}
        first = bytes.fromhex(rpc("getblock", rpc("getblockhash", 1), 0))
        if first[80:] != b"\x01" + funding:
            raise ValueError("native first block differs from the retained P1 funding coinbase")
        rows = []
        for step in STEPS:
            if step == "settle":
                mine(rpc, address, 6)
            txid = transactions[step].txid()
            if _stdin_rpc(rpc, "sendrawtransaction", raw[step].hex()) != txid:
                raise ValueError("node did not accept the exact archived transaction")
            block = mine(rpc, address)
            meta = json.loads(rpc("getblock", block, 1))
            events[step] = confirmed_event(rpc, raw[step], block, meta["tx"], txid)
            rows.append({"operation": step, "height": meta["height"], "block": block,
                         "txid": txid, "transaction_bytes": len(raw[step])})
        if rows[-1]["height"] != 112:
            raise ValueError("P1 settlement must occur at the fixture delivery height")
        receipt = {"node": version, "chain": source["genesis"], "lease_round": state.round_id.hex(),
                   "lease_owner_hash": state.owner.hex(), "lease_zone": state.zone.hex(), "confirmed": rows}
        return Delivery(receipt, checkpoint, address, policy, path, root, settled)

    def sign_parent(rpc, address, policy, previous, funding, funding_vout, **kwargs):
        if kwargs.get("prefix") == "parent_":
            kwargs["signer"] = _key(5)
        return confirm_transition(rpc, address, policy, previous, funding, funding_vout, **kwargs)

    records = reference / "fixtures" / "direct-fixed-experiment" / "signed-child-records.json"
    signed = delegation._read_child_records(records)
    with TemporaryDirectory(prefix="yns-p1-delegated-native-") as work, node(Path(work)) as (rpc, version):
        with patch.multiple(delegation, deliver_mo=replay_parent, confirm_transition=sign_parent):
            return delegation.exercise(
                rpc, version, zone_command=[sys.executable, str(ROOT / "research" / "replay_direct_delegation.py"), "zone-root"],
                child_rules=bytes.fromhex(DIRECT_RULES), evidence=directory / "evidence.json",
                view_out=directory / "view.json", signed_records=signed, transfer_child=True,
            )


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for the native evidence and receipt")
    args = parser.parse_args()
    checkout = Path(os.environ["YNS_DIRECT_FOURTHGRAPH"]).resolve(strict=True)
    git = lambda *args: subprocess.check_output(["git", "-C", str(checkout), *args], text=True, timeout=10).strip()
    if git("rev-parse", "HEAD") != DIRECT_FIXED_REVISION or git("status", "--porcelain"):
        raise ValueError("use the exact clean 4thGraph revision approved by this YNS build")
    proof_dir = Path(os.environ["YNS_COMPACT_PROOF_DIR"])
    seal = read_bounded(Path(os.environ["YNS_COMPACT_P1_SEAL"]), 256)
    journal = read_bounded(proof_dir / "p1" / "expected.journal", 584)
    if len(seal) != 256 or len(journal) != 584 or journal[244:276][::-1].hex() != SETTLE:
        raise ValueError("the archived Groth16 seal and journal must identify the exact P1 SETTLE")
    directory = args.output.resolve()
    directory.mkdir()
    native = _native(checkout, directory)
    files = {name: sha256((directory / name).read_bytes()).hexdigest() for name in ("evidence.json", "view.json")}
    report = {"source": "owned isolated BSV regtest with original P1 delivery", "fourthgraph": DIRECT_FIXED_REVISION,
              "seal_sha256": sha256(seal).hexdigest(), "journal_sha256": sha256(journal).hexdigest(),
              "files": files, "native": native}
    (directory / "receipt.json").write_bytes(json_bytes(report) + b"\n")
    print(json_bytes({"files": files, "routes": native["routes"]}).decode("ascii"))


if __name__ == "__main__":
    main()
