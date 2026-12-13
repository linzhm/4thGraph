#!/usr/bin/env python3
"""Prepare, pack and verify the isolated direct fixed-gate Zone fixture."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
VIEW_SCHEMA = "fourthgraph.namespace.direct-fixed-view/1"
EVIDENCE_SCHEMA = "fourthgraph.namespace.direct-fixed-evidence/1"
LIFECYCLE_VIEW_SCHEMA = "fourthgraph.namespace.direct-fixed-lifecycle-view/1"
LIFECYCLE_EVIDENCE_SCHEMA = "fourthgraph.namespace.direct-fixed-lifecycle-evidence/1"
RELEASE_VIEW_SCHEMA = "fourthgraph.namespace.direct-fixed-release-view/1"
RELEASE_EVIDENCE_SCHEMA = "fourthgraph.namespace.direct-fixed-release-evidence/1"
STEPS = ("root", "path_m", "path_mo", "open", "bid", "settle")
LIFECYCLE = ("fund_lifecycle", "update", "transfer", "renew")
RELEASE = ("release", "re_open", "re_settle")
LEASE_STEPS = ("settle", "update", "transfer", "renew", "re_settle")
FIXTURES = {
    VIEW_SCHEMA: (EVIDENCE_SCHEMA, STEPS, {"settlement": "settle", "expiry": "settle"}),
    LIFECYCLE_VIEW_SCHEMA: (LIFECYCLE_EVIDENCE_SCHEMA, STEPS + LIFECYCLE,
                            {"settlement": "settle", "renewed": "renew", "expiry": "renew"}),
    RELEASE_VIEW_SCHEMA: (RELEASE_EVIDENCE_SCHEMA, STEPS + RELEASE,
                          {"settlement": "settle", "released": "settle", "redelivered": "re_settle"}),
}


def _approved_view(path, digest, phase, tip_height=None):
    from bsv_zone_io import decode, read_bounded

    raw = read_bounded(path, 1024 * 1024)
    if sha256(raw).hexdigest() != digest:
        raise ValueError("view does not match the locally approved digest")
    view = decode(raw)
    if (type(view) is not dict or view.get("schema") not in FIXTURES
            or set(view) != {"schema", "genesis", "checkpoint", "root_outpoint",
                             "headers", "transaction_counts", "views"}
            or set(view["views"]) != set(FIXTURES[view["schema"]][2])):
        raise ValueError("expected an independently approved local node view")
    if tip_height is None:
        if phase not in view["views"]:
            raise ValueError("the selected phase is absent from this approved view")
        return view, view["views"][phase]
    base = view["checkpoint"]["height"]
    if not base < tip_height <= _tip(view)["height"]:
        raise ValueError("selected height is outside the locally approved node view")
    headers = view["headers"]
    index = tip_height - base - 1
    if index >= len(headers):
        raise ValueError("selected height has no locally approved header")
    header = bytes.fromhex(headers[index])
    if len(header) != 80:
        raise ValueError("selected header must be 80 bytes")
    target = sha256(sha256(header).digest()).digest()[::-1].hex()
    return view, {"target": target, "height": tip_height}


def _tip(view):
    return max(view["views"].values(), key=lambda item: item["height"])


def _feed(view, selected, checkout):
    from yns_gossip import ConfirmedEvents

    feed = ConfirmedEvents(view["checkpoint"], checkout)
    feed.register_branch(view["headers"], view["transaction_counts"],
                         target=_tip(view)["target"])
    if feed.target_height(selected["target"]) != selected["height"]:
        raise ValueError("selected target does not match the approved height")
    return feed


def _pack(args, feed, view, selected):
    from bsv_direct_lookup import LOOKUP_SCHEMA
    from bsv_zone_io import decode, json_bytes, read_bounded
    from yns_beef import export_beef_v1
    from yns_direct_bundle import MAX_CONTEXT_BYTES, compact_coverage, encode_bytes

    archive = decode(read_bounded(args.evidence, 4 * 1024 * 1024))
    events = archive["events"]
    expected_schema, steps, endpoints = FIXTURES[view["schema"]]
    if (archive.get("schema") != expected_schema or set(events) != set(steps)
            or any(archive[key] != view[key] for key in view if key != "schema")):
        raise ValueError("node evidence does not match the selected fixture view")
    final_step = args.lease_step or endpoints[args.phase]
    if final_step not in steps:
        raise ValueError("requested Lease step is not present")
    prefix = steps[:steps.index(final_step) + 1]
    ids = {step: feed.ingest(events[step])["txid"] for step in prefix}
    lease_outpoint = {"txid": ids[final_step], "vout": 0}
    if final_step == steps[-1] and lease_outpoint != archive["lease_outpoint"]:
        raise ValueError("archive Lease outpoint differs from its final event")
    blocks = archive["blocks"]
    if not blocks:
        raise ValueError("archive has no coverage blocks")
    first_header = bytes.fromhex(blocks[0]["header_hex"])
    first = feed.target_height(sha256(sha256(first_header).digest()).digest()[::-1].hex())
    creation = feed.target_height(events[final_step]["block_hash"])
    start, end = creation - first, selected["height"] - first + 1
    if not 0 <= start < end <= len(blocks):
        raise ValueError("selected coverage range is unavailable")
    source = export_beef_v1(feed, target=selected["target"], txids=list(ids.values()))
    lease_events = [events[step] for step in LEASE_STEPS if step in ids]
    packed = {"schema": LOOKUP_SCHEMA, "target": selected["target"],
              "path_txids": [ids["path_m"], ids["path_mo"]],
              "lease_outpoint": lease_outpoint,
              "beef_b64": encode_bytes(source),
              "blocks": compact_coverage(blocks[start:end], lease_events),
              "proof": decode(read_bounded(args.record_proof, 64 * 1024))}
    if len(json_bytes(packed)) > MAX_CONTEXT_BYTES:
        raise ValueError("proof exceeds the decoded context limit")
    return packed


def _verify(args, feed, view, selected):
    from bsv_direct_lookup import _verify_on_feed
    from bsv_zone_io import decode, read_bounded
    from yns_direct_bundle import MAX_CONTEXT_BYTES

    package = decode(read_bounded(args.payload, MAX_CONTEXT_BYTES))
    chain_config = {"chain": view["genesis"], "fourthgraph": args.checkout,
                    "root_outpoint": view["root_outpoint"], "view": selected}
    return _verify_on_feed(_wasm(args), chain_config, feed, args.label, args.relative,
                           args.kind, package, guards=None, measure=True)


def _wasm(args):
    return SimpleNamespace(manifest=args.manifest, manifest_sha256=args.manifest_sha256)


def _zone(args):
    from bsv_zone_io import decode, read_bounded, wasm_state

    records = decode(read_bounded(args.records, 64 * 1024))
    key = {"relative": args.relative, "kind": args.kind}
    return {**wasm_state(_wasm(args), "zone_root", records=records),
            "proof": wasm_state(_wasm(args), "prove_zone_record", records=records, key=key)}


def _cli():
    if __name__ != "__main__":
        raise RuntimeError("run this fixture in a dedicated process")
    sys.path[:0] = [str(ROOT / "python"), str(ROOT / "fourthgraph/namespace")]

    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    zone = commands.add_parser("zone", help="compute a Zone root and record opening")
    pack = commands.add_parser("pack", help="prepare a bounded response from the node export")
    verify = commands.add_parser("verify", help="verify a response against a locally approved view")
    zone.add_argument("--records", type=Path, required=True)
    pack.add_argument("--evidence", type=Path, required=True)
    pack.add_argument("--record-proof", type=Path, required=True)
    pack.add_argument("--lease-step", choices=LEASE_STEPS, help="select a specific confirmed Lease head")
    verify.add_argument("--payload", type=Path, required=True)
    verify.add_argument("--label", default="mo")
    for command in (zone, verify):
        command.add_argument("--manifest", type=Path, required=True)
        command.add_argument("--manifest-sha256", required=True)
        command.add_argument("--relative", default="www")
        command.add_argument("--kind", default="A")
    for command in (pack, verify):
        command.add_argument("--checkout", type=Path, required=True)
        command.add_argument("--approved-view", type=Path, required=True)
        command.add_argument("--view-sha256", required=True)
        selection = command.add_mutually_exclusive_group(required=True)
        selection.add_argument("--phase", choices=("settlement", "renewed", "expiry", "released", "redelivered"))
        selection.add_argument("--tip-height", type=int, help="select a height in the locally approved header range")
    args = parser.parse_args()
    if args.command == "pack" and args.tip_height is not None and args.lease_step is None:
        parser.error("pack --tip-height requires an explicit --lease-step")
    try:
        if args.command == "zone":
            result = _zone(args)
        else:
            from bsv_zone_io import json_bytes
            import yns_namespace
            from yns_direct_fixed_source import DIRECT_FIXED_REVISION

            yns_namespace.FOURTHGRAPH_REVISION = DIRECT_FIXED_REVISION
            view, selected = _approved_view(args.approved_view, args.view_sha256, args.phase, args.tip_height)
            with yns_namespace.approved_session(args.checkout):
                feed = _feed(view, selected, args.checkout)
                operation = _pack if args.command == "pack" else _verify
                result = operation(args, feed, view, selected)
            if args.command == "pack":
                sys.stdout.buffer.write(json_bytes(result))
                return
        print(json.dumps(result, indent=2))
    except (KeyError, TypeError, OSError, ValueError) as error:
        parser.exit(2, f"direct fixed-gate Zone fixture: {error}\n")


if __name__ == "__main__":
    _cli()
