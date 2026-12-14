"""Isolated unsigned mo.yes registration and holder-update rehearsal."""
import argparse
from hashlib import new, sha256
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

PROJECT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PROJECT / "resolver" / p) for p in ("python", "fourthgraph/namespace")]
from build_direct_fixed import build as build_auction
from build_direct_fixed_lease import build as build_lease
from build_zone_state import build as build_zone
from namespace_project.path import PathState, compile_path, tx
from namespace_project.direct_fixed_delivery import free_output
from namespace_project.direct_fixed_source import compile_source, GENERATOR
from namespace_project.direct_fixed_wasm import DirectAuctionWasm
from namespace_project.direct_fixed_lease import lease_state
from namespace_project.direct_fixed_lease_wasm import DirectLeaseWasm
from bsv_direct_lookup import direct_query, _open_lease_record
from bsv_zone_io import wasm_state, record_opening_value

ANCHOR = "483d133e4e4e5f83b92dedc8081cbe9aa91796cf109b58a81232bedc9ca2a289"
KEY = {"relative": "@", "kind": "A"}
FEES = dict(min_fee_sats=5000, max_fee_sats=5000)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def advance(live, candidate):
    """Spend only fixture outputs created in this rehearsal, once."""
    inputs = {(i.txid, i.vout) for i in candidate.inputs}
    require(len(inputs) == len(candidate.inputs) and inputs <= live, "missing or spent fixture input")
    live.difference_update(inputs)
    live.update((candidate.txid_wire(), i) for i in range(len(candidate.outputs)))


def register(policy, sponsor, live):
    path = compile_path(free_output(policy))
    parent = tx.Transaction((tx.Input(b"R" * 32, 0),), (path.path(PathState()),))
    require(parent.txid() == ANCHOR, "unexpected synthetic Path root")
    index = 0
    for i, char in enumerate("mo"):
        parent = path.candidate(parent, index, sponsor, i, char)
        advance(live, parent)
        try:
            path.state(parent.outputs[1]).expand(char)
        except ValueError:
            pass
        else:
            raise ValueError("duplicate character allocation")
        index = 2
    require(path.state(parent.outputs[index]).prefix == b"mo", "wrong allocated path")
    return parent


def run(work, name, before, after):
    require(name == "mo.yes" and direct_query(name[:-4], "A") == ("mo", "@"), "fixture requires mo.yes")
    require(before != after, "update requires a changed A record")
    profile = json.loads((PROJECT / "reference/fixtures/direct-fixed-experiment/public-profile.json").read_bytes())
    policy = compile_source(bytes.fromhex(profile["chain_id"]), tuple(map(bytes.fromhex, profile["prefix_payees"])))
    sponsor = tx.Transaction((tx.Input(b"S" * 32, 0),),
                             tuple(tx.Output(n, b"\x51") for n in (30000, 30000, 72200, 5000, 5000)))
    live = {(bytes.fromhex(ANCHOR)[::-1], 0)}
    live.update((sponsor.txid_wire(), i) for i in range(len(sponsor.outputs)))
    free = register(policy, sponsor, live)
    try:
        register(policy, sponsor, live)
    except ValueError as exc:
        require(str(exc) == "missing or spent fixture input", "unexpected duplicate error")
    else:
        raise ValueError("root spent twice")

    def adapter(builder, kind, directory):
        package = work / directory
        digest = builder(PROJECT.parents[1], package)["package"]["sha256"]
        return kind(package / "manifest.json", digest)

    auction = adapter(build_auction, DirectAuctionWasm, "auction")
    holder = adapter(build_lease, DirectLeaseWasm, "lease")
    manifest = build_zone(work / "zone")
    zone = SimpleNamespace(manifest=Path(manifest["file"]), manifest_sha256=manifest["sha256"])

    def commit(address):
        records = [{"key": KEY, "value": str(address)}]
        root = wasm_state(zone, "zone_root", records=records)["zone"]
        def proof(key):
            return wasm_state(zone, "prove_zone_record", records=records, key=key)
        return bytes.fromhex(root), proof(KEY), (proof({"relative": "@", "kind": "YNSOFFLINE"}), None)

    def resolve(head, opening):
        state = lease_state(policy, head.outputs[0])
        result = _open_lease_record(zone, state.zone.hex(), "@", "A", *opening)
        require(result["status"] == "current", "unverified opening")
        return record_opening_value(result["record"])

    owner = new("ripemd160", sha256(GENERATOR).digest()).digest()
    root, *initial = commit(before)
    opened = auction.construct_open(policy, free.serialize(), 0, sponsor.serialize(), 2,
                                    bidder=owner, zone=root, gate_height=114, **FEES).transaction
    advance(live, opened)
    lease = auction.construct_settle(policy, opened.serialize(), sponsor.serialize(), 3, **FEES).transaction
    advance(live, lease)
    old = lease_state(policy, lease.outputs[0])
    require(old.owner == owner and resolve(lease, initial) == str(before), "initial resolution failed")
    updated, *replacement = commit(after)
    def prepare(public_key):
        return holder.prepare_lease(policy, lease.serialize(), sponsor.serialize(), 4, action="update",
                                    owner=old.owner, owner_public_key=public_key, zone=updated,
                                    credits=old.credits, **FEES).transaction

    try:
        prepare(b"\x03" + GENERATOR[1:])
    except ValueError as exc:
        require("owner public key" in str(exc), "unexpected owner rejection")
    else:
        raise ValueError("wrong holder accepted")
    change = prepare(GENERATOR)
    advance(live, change)
    current = lease_state(policy, change.outputs[0])
    require((change.inputs[0].txid, change.inputs[0].vout) == (lease.txid_wire(), 0)
            and (current.owner, current.round_id, current.credits) == (old.owner, old.round_id, old.credits),
            "update changed holder or lineage")
    require(resolve(change, replacement) == str(after), "updated record rejected")
    try:
        resolve(change, initial)
    except ValueError:
        pass
    else:
        raise ValueError("previous record accepted under updated root")
    return dict(scope="unsigned_offline_fixture", name=name, root=ANCHOR, before=str(before), after=str(after),
                initial_zone=old.zone.hex(), updated_zone=current.zone.hex(), stale_rejected=True,
                duplicate_rejected=True, wrong_key_rejected=True, holder_authorized=False, chain_verified=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=["mo.yes"])
    parser.add_argument("before", type=IPv4Address)
    parser.add_argument("after", type=IPv4Address)
    os.environ.update(CARGO_NET_OFFLINE="true", GOPROXY="off", GOTOOLCHAIN="local")
    with TemporaryDirectory() as tmp:
        print(json.dumps(run(Path(tmp), **vars(parser.parse_args())), sort_keys=True))
