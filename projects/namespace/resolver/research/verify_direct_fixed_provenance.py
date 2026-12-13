#!/usr/bin/env python3
"""Verify a V8 fixed-gate receipt and www.mo A on an approved regtest view."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
MATRIX_VIEW = "fourthgraph.namespace.direct-fixed-matrix-view/1"
DELIVERY_VIEW = "fourthgraph.namespace.direct-fixed-view/1"


def approved_view(args):
    from bsv_zone_io import decode, read_bounded
    from research.replay_direct_fixed_zone import LIFECYCLE_VIEW_SCHEMA

    raw = read_bounded(args.view, 1024 * 1024)
    if sha256(raw).hexdigest() != args.view_sha256:
        raise ValueError("view differs from the independently approved digest")
    view = decode(raw)
    phases_by_schema = {
        MATRIX_VIEW: {"settlement"},
        DELIVERY_VIEW: {"settlement", "expiry"},
        LIFECYCLE_VIEW_SCHEMA: {"settlement", "renewed", "expiry"},
    }
    if (set(view) != {"schema", "genesis", "checkpoint", "root_outpoint", "headers", "transaction_counts", "views"}
            or set(view["views"]) != phases_by_schema.get(view["schema"])):
        raise ValueError("expected an approved fixed-gate node view")
    phases = view["views"]
    if ((args.tip_height is None and args.phase not in phases)
            or any(set(item) != {"target", "height"} for item in phases.values())):
        raise ValueError("selected phase is absent or malformed in the approved view")
    return view, len(raw)


def verify(args):
    from bsv_direct_compact import (
        COMPACT_BYTES, COMPACT_SCHEMA, COMPACT_SUCCESSOR_SCHEMA, JOURNAL_BYTES, MAX_COMPACT_PACKET,
        CompactProvenance, verify_selected_delivery,
    )
    from bsv_zone_io import decode, json_bytes, read_bounded, save_atomic
    from yns_direct_bundle import MAX_CONTEXT_BYTES, compact_coverage, encode_bytes
    from yns_direct_fixed_source import DIRECT_FIXED_REVISION
    from yns_gossip import ConfirmedEvents
    import yns_namespace

    yns_namespace.FOURTHGRAPH_REVISION = DIRECT_FIXED_REVISION
    if args.packet_out is not None and args.receipt_format != "compact":
        raise ValueError("a wire packet requires a compact Groth16 seal")
    if args.funding_beef is not None and args.lease_txid is None:
        raise ValueError("external funding requires the terminal Lease transaction ID")
    pins = CompactProvenance(args.host.absolute(), args.host_sha256, args.image_id)
    journal = read_bounded(args.journal, JOURNAL_BYTES)
    receipt = read_bounded(args.receipt, COMPACT_BYTES if args.receipt_format == "compact" else 16 * 1024 * 1024)
    view, view_size = approved_view(args)
    anchors_raw = read_bounded(args.anchors, 64 * 1024)
    opening_raw = read_bounded(args.zone_opening, 64 * 1024)
    coverage_raw = read_bounded(args.coverage, 2 * 1024 * 1024) if args.coverage else b""
    anchors, opening = decode(anchors_raw), decode(opening_raw)
    blocks = decode(coverage_raw) if coverage_raw else []
    successor, funding_raw = None, b""
    if args.lease_txid is not None:
        blocks = compact_coverage(blocks, [])
        funding_raw = read_bounded(args.funding_beef, MAX_CONTEXT_BYTES // 4 * 3) if args.funding_beef else b""
        successor = ({"txid": args.lease_txid, "vout": 0}, encode_bytes(funding_raw) if args.funding_beef else None)

    checkout = args.checkout.resolve(strict=True)
    with yns_namespace.approved_session(checkout):
        feed = ConfirmedEvents(view["checkpoint"], checkout)
        tip = view["views"].get("expiry", view["views"]["settlement"])
        feed.register_branch(view["headers"], view["transaction_counts"], target=tip["target"])
        if args.tip_height is None:
            selected = view["views"][args.phase]
        else:
            target, _ = feed.header_at_height(tip["target"], args.tip_height)
            selected = {"target": target, "height": args.tip_height}
        if feed.target_height(selected["target"]) != selected["height"]:
            raise ValueError("approved view declares the wrong selected height")
        chain = {"chain": view["genesis"], "root_outpoint": view["root_outpoint"], "fourthgraph": checkout,
                 "view": selected}
        wasm = SimpleNamespace(manifest=args.zone_manifest, manifest_sha256=args.zone_manifest_sha256)
        result = verify_selected_delivery(wasm, chain, feed, pins, journal, receipt, anchors, opening, blocks,
                                          receipt_format=args.receipt_format,
                                          expected_settlement=view["views"]["settlement"], successor=successor)
    lease = result.pop("lease")
    result.update(lease_outpoint=lease["lease_outpoint"], expiry_height=lease["expiry_height"])
    if args.packet_out is not None:
        if result["status"] not in {"record", "record_absent", "expired", "unsupported"}:
            raise ValueError("the compact packet does not establish a resolver result")
        packet = {"schema": COMPACT_SCHEMA, **selected, "receipt": encode_bytes(receipt),
                  "journal": encode_bytes(journal), "anchors": anchors, "opening": opening, "coverage": blocks}
        if successor is not None:
            terminal, funding = successor
            packet.update(schema=COMPACT_SUCCESSOR_SCHEMA, lease_outpoint=terminal, funding=funding)
        raw_packet = json_bytes(packet)
        if len(raw_packet) > MAX_COMPACT_PACKET:
            raise ValueError("the verified compact packet exceeds the wire limit")
        save_atomic(args.packet_out, raw_packet)

    material = {"receipt": len(receipt), "journal": len(journal), "anchors": len(anchors_raw),
                "zone_opening": len(opening_raw), "coverage": len(coverage_raw)}
    if successor is not None:
        material["coverage"] = len(json_bytes(blocks))
        material["external_funding_beef"] = len(funding_raw)
    return result | {"peer_material_bytes": material, "peer_total_bytes": sum(material.values()),
                     "approved_view_bytes": view_size}


def main():
    sys.path[:0] = [str(ROOT), str(ROOT / "python"), str(ROOT / "fourthgraph" / "namespace")]
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("view", "checkout", "host", "receipt", "journal", "anchors", "zone-manifest", "zone-opening"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    for name in ("view-sha256", "host-sha256", "image-id", "zone-manifest-sha256"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--receipt-format", choices=("full", "compact"), required=True)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--phase", choices=("settlement", "renewed", "expiry"), default="settlement")
    selection.add_argument("--tip-height", type=int, help="select a height in the approved header range")
    parser.add_argument("--coverage", type=Path, help="complete raw blocks when needed after the Lease is created")
    parser.add_argument("--lease-txid", help="verify a terminal Lease at output zero using the complete suffix")
    parser.add_argument("--funding-beef", type=Path, help="confirmed funding transactions outside the coverage")
    parser.add_argument("--packet-out", type=Path, help="write the verified compact Overlay packet")
    try:
        result = verify(parser.parse_args())
    except (ImportError, KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, f"provenance verification failed: {error}\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
