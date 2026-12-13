"""Mine owner RELEASE, reopen its exact Free, and deliver a new direct Lease."""

from argparse import ArgumentParser
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from namespace_project._fixture import _key, sign_digest
from namespace_project.direct_fixed_bid import tx
from namespace_project.direct_fixed_delivery import free_output
from namespace_project.direct_fixed_evidence import export_release
from namespace_project.direct_fixed_lease import lease_state
from namespace_project.direct_fixed_lease_wasm import DirectLeaseWasm
from namespace_project.direct_fixed_wasm import DirectAuctionWasm
from verify_direct_fixed_delivery_node import (
    OPEN_FEE, PROFILE, SETTLE_FEE, confirm, deliver_mo, mine_auction, sign_sponsor, zone_root,
)
from verify_direct_fixed_lifecycle_node import TRANSITION_FEE
from verify_node import node


def exercise(rpc, version, *, auction, lease, old_zone, new_zone, evidence, view_out):
    events = {}
    price_floor = json.loads(PROFILE.read_bytes())["price_floor"]
    delivered = deliver_mo(rpc, version, winner_zone_root=old_zone, events=events, wasm_auction=auction,
                           extra_funding=(TRANSITION_FEE, price_floor + OPEN_FEE, SETTLE_FEE))
    report, previous, funding = delivered.report, delivered.settled, delivered.root
    address, policy = delivered.address, delivered.policy
    funding_vout = len(funding.outputs) - 4
    old = lease_state(policy, previous.outputs[0])
    holder, holder_public, _ = _key(6)
    new_holder = _key(8)[2]
    prepared = lease.prepare_lease(
        policy, previous.serialize(), funding.serialize(), funding_vout, action="release",
        owner=old.owner, zone=old.zone, credits=old.credits, owner_public_key=holder_public,
        min_fee_sats=TRANSITION_FEE, max_fee_sats=TRANSITION_FEE,
    )
    released = prepared.assemble(lambda _prev, _candidate, _index, digest: sign_digest(holder, digest), sign_sponsor)
    release = confirm(rpc, address, "release", released, (previous, funding), events=events)
    if rpc("gettxout", previous.txid(), 0, "false") not in ("", "null"):
        raise ValueError("the node still has the released Lease")
    free = free_output(policy)
    coin = json.loads(rpc("gettxout", released.txid(), 0, "false"), parse_float=Decimal)
    if (released.outputs != (free,) or release["fee_sats"] != TRANSITION_FEE
            or (coin["bestblock"], coin["confirmations"], coin["scriptPubKey"]["hex"],
                coin["value"] * 100_000_000) != (release["block"], 1, free.script.hex(), free.value)):
        raise ValueError("the released Lease did not produce exactly one confirmed canonical Free")

    settled, _, round_id, reopened_rows = mine_auction(
        rpc, address, policy, released, funding, "mo", opener=new_holder, winner=new_holder,
        initial_zone=new_zone, final_zone=new_zone, gate_height=release["height"] + 8, events=events,
        prefix="re_", wasm_auction=auction, participants=1, funding_vout=funding_vout + 1,
    )
    if (reopened_rows[0]["inputs"][0] != released.txid() + ":0"
            or rpc("gettxout", released.txid(), 0, "false") not in ("", "null")
            or old.round_id == round_id):
        raise ValueError("the next auction must consume this Free and establish a new round")

    rows = [*report["confirmed"], release, *reopened_rows]
    return report | {
        "confirmed": rows,
        "wasm_release": {"manifest_sha256": lease.host.digest,
                         "module_sha256": lease.host.package["module"]["sha256"]},
        "released_free": released.txid() + ":0",
        "release_output_sha256d": tx.hash256(free.serialize()).hex(),
        "new_lease_outpoint": settled.txid() + ":0",
        "new_lease_round": round_id.hex(),
        "evidence": export_release(rpc, evidence, view_out, genesis=report["chain"],
                                   checkpoint=delivered.checkpoint, rows=rows, events=events),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("auction", "lease"):
        parser.add_argument(f"--{name}-wasm-manifest", type=Path, required=True)
        parser.add_argument(f"--{name}-wasm-sha256", required=True)
    parser.add_argument("--old-zone", type=zone_root, required=True)
    parser.add_argument("--new-zone", type=zone_root, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--view-out", type=Path, required=True)
    args = parser.parse_args()
    if args.old_zone == args.new_zone:
        parser.error("the new generation must commit a distinct fixture Zone")
    outputs = (args.evidence.resolve(), args.view_out.resolve())
    if outputs[0] == outputs[1] or any(path.exists() or not path.parent.is_dir() for path in outputs):
        parser.error("export requires two new files in existing directories")
    auction = DirectAuctionWasm(args.auction_wasm_manifest, args.auction_wasm_sha256)
    if getattr(auction, "open_rule", None) is None or "settle" not in auction.host.package["paths"]:
        parser.error("the approved auction package must support OPEN, BID and SETTLE")
    lease = DirectLeaseWasm(args.lease_wasm_manifest, args.lease_wasm_sha256)
    if "release" not in lease.host.package["paths"]:
        parser.error("the approved Lease package must support RELEASE")
    with TemporaryDirectory(prefix="namespace-release-node-") as directory, node(Path(directory)) as (rpc, version):
        result = exercise(rpc, version, auction=auction, lease=lease, old_zone=args.old_zone, new_zone=args.new_zone,
                          evidence=args.evidence, view_out=args.view_out)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
