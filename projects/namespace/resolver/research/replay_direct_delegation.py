#!/usr/bin/env python3
"""Prepare proofs from the isolated direct-pay delegation node export."""

import argparse
from hashlib import sha256
import os
from pathlib import Path
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
MAX_ZONE_INPUT = 64 * 1024
VIEW_SCHEMA = "fourthgraph.namespace.direct-fixed-delegation-view/1"
EVIDENCE_SCHEMA = "fourthgraph.namespace.direct-fixed-delegation-evidence/1"
SIGNED_VIEW_SCHEMA = "fourthgraph.namespace.direct-fixed-signed-delegation-view/1"
SIGNED_EVIDENCE_SCHEMA = "fourthgraph.namespace.direct-fixed-signed-delegation-evidence/1"
LOOKUP_SCHEMA = "yns.direct-delegated-lookup/1"
PHASE_HEADS = {
    "delegated": ("parent_update", "child_settle"),
    "renewed": ("parent_transfer", "child_renew"),
    "current": ("parent_post_update", "child_renew"),
    "child_transfer": ("parent_post_update", "child_transfer"),
    "child_live_renew": ("parent_post_update", "child_live_renew"),
    "expiry": ("parent_post_update", "child_renew"),
}
HOLDER_PHASES = ("child_transfer", "child_live_renew")
ROUTE_STEPS = {
    "parent": ("mo", "root", "settle", "parent_post_update", ("path_m", "path_mo")),
    "child": ("pay", "child_root", "child_settle", "child_renew",
              ("child_path_p", "child_path_pa", "child_path_pay")),
}
NAME, KIND = "api.pay.mo", "A"


def _wasm():
    return SimpleNamespace(manifest=Path(os.environ["YNS_DIRECT_ZONE_MANIFEST"]),
                           manifest_sha256=os.environ["YNS_DIRECT_ZONE_MANIFEST_SHA256"])


def _zone_root():
    from bsv_zone_io import decode, wasm_state

    raw = sys.stdin.buffer.read(MAX_ZONE_INPUT + 1)
    if not raw or len(raw) > MAX_ZONE_INPUT:
        raise ValueError("invalid Zone input size")
    request = decode(raw)
    if (type(request) is not dict or set(request) != {"command", "records"}
            or request["command"] != "zone_root" or type(request["records"]) is not list):
        raise ValueError("expected one zone_root request")
    return wasm_state(_wasm(), "zone_root", records=request["records"])


def _approved_view(path, digest, phase=None):
    from bsv_zone_io import decode, read_bounded

    raw = read_bounded(path, 1024 * 1024)
    if sha256(raw).hexdigest() != digest:
        raise ValueError("view does not match the locally approved digest")
    view = decode(raw)
    if (type(view) is not dict or view.get("schema") not in (VIEW_SCHEMA, SIGNED_VIEW_SCHEMA)
            or set(view) != {"schema", "genesis", "checkpoint", "root_outpoint",
                             "headers", "transaction_counts", "views"}):
        raise ValueError("expected the independently approved delegation view")
    if type(view["views"]) is not dict:
        raise ValueError("expected delegation view phases")
    phases = set(view["views"])
    required = {"settlement", "delegated", "renewed", "current"}
    if view["schema"] == SIGNED_VIEW_SCHEMA:
        valid = (required <= phases <= required | set(HOLDER_PHASES) | {"expiry"}
                 and len(phases.intersection(HOLDER_PHASES)) <= 1)
    else:
        valid = phases == required | {"expiry"}
    if not valid:
        raise ValueError("wrong phases for the approved delegation view")
    if phase is not None and phase not in phases:
        raise ValueError("requested phase is absent from the approved delegation view")
    return view


def _archive(path, view):
    from bsv_zone_io import decode, read_bounded

    archive = decode(read_bounded(path, 4 * 1024 * 1024))
    schema = SIGNED_EVIDENCE_SCHEMA if view["schema"] == SIGNED_VIEW_SCHEMA else EVIDENCE_SCHEMA
    if (type(archive) is not dict or archive.get("schema") != schema
            or set(archive) != set(view) | {"routes", "events", "blocks", "zones"}
            or any(archive[key] != view[key] for key in view if key != "schema")
            or set(archive["routes"]) != set(ROUTE_STEPS)
            or set(archive["zones"]) != {"parent_initial", "parent_active", "parent_current", "child"}
            or type(archive["events"]) is not dict):
        raise ValueError("node evidence does not match the approved delegation view")
    if archive["routes"]["parent"]["root_outpoint"] != view["root_outpoint"]:
        raise ValueError("archive parent root differs from the independently approved root")
    return archive


def _point(ids, step):
    return {"txid": ids[step], "vout": 0}


def _route(archive, ids, side, head):
    label, root, settlement, final, path = ROUTE_STEPS[side]
    if side == "child":
        final = next((phase for phase in HOLDER_PHASES if phase in archive["views"]), final)
    lane = archive["routes"][side]
    if (type(lane) is not dict or set(lane) != {"label", "root_outpoint", "settlement_outpoint",
                                                "lease_outpoint", "path_events"}
            or lane["label"] != label or lane["path_events"] != list(path)
            or lane["root_outpoint"]["txid"] != ids[root]
            or lane["settlement_outpoint"] != _point(ids, settlement)
            or lane["lease_outpoint"] != _point(ids, final)):
        raise ValueError(f"archive {side} route does not match the proved events")
    return {"path_txids": [ids[step] for step in path], "lease_outpoint": _point(ids, head)}


def _coverage(feed, archive, proved, selected, heads):
    creation = min(feed.target_height(proved[head]["block_hash"]) for head in heads)
    return _coverage_from(feed, archive, proved, selected, creation)


def _coverage_from(feed, archive, proved, selected, creation):
    from yns_direct_bundle import compact_coverage

    blocks = archive["blocks"]
    if type(blocks) is not list or not blocks:
        raise ValueError("archive has no coverage blocks")
    header = bytes.fromhex(blocks[0]["header_hex"])
    first = feed.target_height(sha256(sha256(header).digest()).digest()[::-1].hex())
    start, end = creation - first, selected["height"] - first + 1
    if not 0 <= start < end <= len(blocks):
        raise ValueError("selected coverage range is unavailable")
    return compact_coverage(blocks[start:end], proved.values())


def _compact_parent(args, feed, archive, ids, proved, selected, heads):
    from bsv_direct_compact import COMPACT_BYTES, JOURNAL_BYTES, JOURNAL_TAG
    from bsv_zone_io import read_bounded
    from yns_direct_bundle import encode_bytes

    receipt = read_bounded(args.parent_receipt, COMPACT_BYTES)
    journal = read_bounded(args.parent_journal, JOURNAL_BYTES)
    if len(receipt) != COMPACT_BYTES or len(journal) != JOURNAL_BYTES or not journal.startswith(JOURNAL_TAG):
        raise ValueError("expected the compact parent receipt and its V8 journal")
    opening, final_bid, delivery = (journal[start:start + 32][::-1].hex() for start in (180, 212, 244))
    if (opening, delivery) != (ids["open"], ids["settle"]):
        raise ValueError("parent journal does not match the confirmed delegation archive")
    anchors = {}
    names = {ids[name]: name for name in proved}
    for txid in dict.fromkeys((opening, final_bid, delivery)):
        if txid not in names:
            raise ValueError("parent journal transaction is absent from the approved archive")
        name = names[txid]
        event = proved[name]
        height = feed.target_height(event["block_hash"])
        count = feed.header_at_height(selected["target"], height)[1].transaction_count
        anchors[name] = {"txid": txid, "height": height, "block_hash": event["block_hash"],
                         "position": event["position"], "transaction_count": count, "siblings": event["siblings"]}
    settlement = anchors["settle"]
    first = settlement["height"] + (settlement["position"] == settlement["transaction_count"] - 1)
    inputs = set()
    for name, event in proved.items():
        if name != "child_root" and name.startswith(("child_", "parent_")):
            transaction = feed.tx.Transaction.parse(bytes.fromhex(event["transaction_hex"]))
            dependencies = transaction.inputs[1:] if name.startswith("parent_") else transaction.inputs
            inputs.update(item.txid[::-1].hex() for item in dependencies)
    external = {name: event for name, event in proved.items()
                if feed.target_height(event["block_hash"]) < first
                and (name.startswith("child_") or ids[name] in inputs)}
    external[heads[1]] = proved[heads[1]]
    parent = {"receipt": encode_bytes(receipt), "journal": encode_bytes(journal),
              "anchors": anchors, "lease_outpoint": _point(ids, heads[0])}
    return parent, external, _coverage_from(feed, archive, external, selected, first)


def _feed(view, selected, checkout):
    """Register the approved header prefix without inventing a future phase."""
    from yns_gossip import ConfirmedEvents

    headers = view["headers"]
    if type(headers) is not list or not headers:
        raise ValueError("approved view requires a nonempty header branch")
    tip = sha256(sha256(bytes.fromhex(headers[-1])).digest()).digest()[::-1].hex()
    feed = ConfirmedEvents(view["checkpoint"], checkout)
    feed.register_branch(headers, view["transaction_counts"], target=tip)
    last_phase = next(name for name in ("expiry", *HOLDER_PHASES, "current") if name in view["views"])
    last = view["views"][last_phase]
    if tip != last["target"] or feed.target_height(tip) != last["height"]:
        raise ValueError("approved branch tip differs from its last view")
    if feed.target_height(selected["target"]) != selected["height"]:
        raise ValueError("selected target does not match the approved height")
    return feed


def _openings(zones, phase):
    from bsv_zone_io import wasm_state

    wasm = _wasm()
    parent = zones["parent_current" if phase in {"current", *HOLDER_PHASES, "expiry"} else "parent_active"]
    child = zones["child"]

    def proof(records, relative, kind):
        return wasm_state(wasm, "prove_zone_record", records=records, key={"relative": relative, "kind": kind})

    zone = wasm_state(wasm, "prove_leased_zone", name=NAME, kind=KIND,
                      parent_records=parent, child_records=child)
    return {
        "zone": zone,
        "cut_at_open": proof(zones["parent_active"], "pay", "YNSDELEGATION"),
        "parent_policy": proof(parent, "@", "YNSOFFLINE"),
        "child_policy": proof(child, "@", "YNSOFFLINE"),
        "child_cut": proof(child, "api", "YNSDELEGATION"),
    }


def _pack(args):
    from bsv_direct_delegation import DELEGATED_COMPACT_SCHEMA
    from bsv_direct_lookup import DIRECT_PROFILE
    from bsv_zone_io import json_bytes
    from yns_beef import export_beef_v1
    from yns_direct_bundle import MAX_DELEGATION_CONTEXT_BYTES, encode_bytes
    from yns_direct_fixed_source import DIRECT_FIXED_REVISION
    import yns_namespace

    view = _approved_view(args.approved_view, args.view_sha256, args.phase)
    archive = _archive(args.evidence, view)
    selected = view["views"][args.phase]
    yns_namespace.FOURTHGRAPH_REVISION = DIRECT_FIXED_REVISION
    with yns_namespace.approved_session(args.checkout):
        feed = _feed(view, selected, args.checkout)
        events = archive["events"]
        ids = {name: feed.ingest(event)["txid"] for name, event in events.items()}
        phase = args.phase
        if phase == "expiry":
            phase = next((name for name in HOLDER_PHASES if name in view["views"]), phase)
        heads = PHASE_HEADS[phase]
        parent, child = (_route(archive, ids, side, head) for side, head in zip(ROUTE_STEPS, heads, strict=True))
        proved = {name: event for name, event in events.items()
                  if feed.target_height(event["block_hash"]) <= selected["height"]}
        schema = LOOKUP_SCHEMA
        if args.parent_receipt is not None:
            parent, proved, blocks = _compact_parent(args, feed, archive, ids, proved, selected, heads)
            schema = DELEGATED_COMPACT_SCHEMA
        else:
            blocks = _coverage(feed, archive, proved, selected, heads)
        beef = export_beef_v1(feed, target=selected["target"], txids=[ids[name] for name in proved])
        route = {"schema": schema, "target": selected["target"], "parent": parent, "child": child,
                 "beef_b64": encode_bytes(beef), "blocks": blocks,
                 **_openings(archive["zones"], args.phase)}
        payload = {"profile": DIRECT_PROFILE, "delegation": route}
        if len(json_bytes(payload)) > MAX_DELEGATION_CONTEXT_BYTES:
            raise ValueError("delegation exceeds the decoded context limit")
        if args.admission_out is not None:
            admission = export_beef_v1(feed, target=selected["target"], txids=[ids[heads[1]]])
            with args.admission_out.open("xb") as output:
                output.write(admission)
    return payload


def main():
    sys.path[:0] = [str(ROOT / "python"), str(ROOT / "fourthgraph/namespace")]
    from bsv_zone_io import json_bytes

    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("zone-root", help="compute a WASI Zone root from JSON stdin")
    pack = commands.add_parser("pack", help="pack one approved delegation proof")
    pack.add_argument("--evidence", type=Path, required=True)
    pack.add_argument("--approved-view", type=Path, required=True)
    pack.add_argument("--view-sha256", required=True)
    pack.add_argument("--phase", choices=PHASE_HEADS, required=True)
    pack.add_argument("--checkout", type=Path, required=True)
    pack.add_argument("--admission-out", type=Path, help="write the child head's BRC-22 BEEF to a new file")
    pack.add_argument("--parent-receipt", type=Path, help="compact V8 receipt for the actual parent settlement")
    pack.add_argument("--parent-journal", type=Path, help="V8 journal for the compact parent receipt")
    args = parser.parse_args()
    if args.command == "pack" and ((args.parent_receipt is None) != (args.parent_journal is None)):
        parser.error("supply both the compact parent receipt and its journal")
    try:
        payload = _zone_root() if args.command == "zone-root" else _pack(args)
        sys.stdout.buffer.write(json_bytes(payload) + b"\n")
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.exit(2, f"direct delegation replay: {error}\n")


if __name__ == "__main__":
    main()
