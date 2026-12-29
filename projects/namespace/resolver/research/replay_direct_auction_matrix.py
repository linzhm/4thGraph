#!/usr/bin/env python3
"""Measure and replay a mined 4thGraph matrix corpus without serving it."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
VIEW_SCHEMA = "fourthgraph.namespace.direct-fixed-matrix-view/1"
OFFLINE_MATRIX_BYTES = 16 * 1024 * 1024
PARTICIPANTS = (1, 8, 32)


def read_matrix(directory, approved_view_sha256):
    from bsv_zone_io import decode, read_bounded

    view_raw = read_bounded(directory / "view.json", 1024 * 1024)
    view_digest = sha256(view_raw).hexdigest()
    if view_digest != approved_view_sha256:
        raise ValueError("matrix view does not match the independently approved digest")
    view = decode(view_raw)
    if (set(view) != {"schema", "genesis", "checkpoint", "root_outpoint", "headers", "transaction_counts", "views"}
            or view["schema"] != VIEW_SCHEMA or set(view["views"]) != {"settlement"}):
        raise ValueError("expected the independently approved settlement view for a direct auction matrix")
    selected = view["views"]["settlement"]
    if set(selected) != {"target", "height"}:
        raise ValueError("expected a settlement block hash and height")
    context = {key: view[key] for key in ("checkpoint", "headers", "transaction_counts")} | selected

    events_raw = read_bounded(directory / "events.ndjson", OFFLINE_MATRIX_BYTES)
    rows = events_raw.splitlines()
    participants = len(rows) - 4  # Root, both Path spends and SETTLE are outside the bids.
    if participants not in PARTICIPANTS:
        raise ValueError("expected a corpus for 1, 8 or 32 participants including OPEN")
    bids = (["bid"] + [f"bid_{i}" for i in range(2, participants)]) if participants > 1 else []
    expected = ["root", "path_m", "path_mo", "open", *bids, "settle"]
    events = {}
    for step, row in zip(expected, rows, strict=True):
        event = decode(row)
        if event.pop("operation") != step:
            raise ValueError("unexpected or out-of-order matrix transaction")
        events[step] = event

    coverage_raw = read_bounded(directory / "coverage.json", 2 * 1024 * 1024)
    blocks = decode(coverage_raw)
    if type(blocks) is not list or len(blocks) != 1:
        raise ValueError("matrix coverage must contain the complete settlement block")
    corpus_sizes = {"view_archive_bytes": len(view_raw), "event_archive_bytes": len(events_raw),
                    "coverage_archive_bytes": len(coverage_raw)}
    return view, context, events, bids, blocks, corpus_sizes


def compact_context_bytes(payload):
    # Measure the same inner encoding offline even when the public context
    # gate rejects the JSON. These bytes omit the outer BRC-24/HTTP response.
    module = (ROOT / "fourthgraph" / "namespace" / "overlay" / "context.mjs").as_uri()
    source = (
        "import { readFileSync } from 'node:fs'; "
        f"import {{ encodeContext }} from {json.dumps(module)}; "
        f"console.log(encodeContext(JSON.parse(readFileSync(0, 'utf8')), true, {OFFLINE_MATRIX_BYTES}).length);"
    )
    completed = subprocess.run(["node", "--input-type=module", "-e", source], input=payload,
                               stdout=subprocess.PIPE, check=True, timeout=30)
    return int(completed.stdout)


def replay(args, *, window_only=False):
    from bsv_direct_lookup import (
        DIRECT_PROFILE, DIRECT_RULES, LOOKUP_SCHEMA, _local_profile, _open_lease_record, direct_verify,
    )
    from bsv_zone_io import decode, json_bytes, read_bounded, record_opening_value, wasm_state
    from yns_beef import export_beef_v1
    from yns_direct_bundle import MAX_CONTEXT_BYTES, compact_coverage, encode_bytes, expand_coverage
    from yns_direct_fixed_source import DIRECT_FIXED_REVISION, compile_direct_fixed_profile, verify_direct_fixed_source
    from yns_gossip import ConfirmedEvents
    from yns_outpoint_observation import verify_lease_coverage
    import yns_namespace

    yns_namespace.FOURTHGRAPH_REVISION = DIRECT_FIXED_REVISION
    view, context, events, bids, blocks, corpus_sizes = read_matrix(args.corpus, args.view_sha256)
    checkout = args.checkout.resolve(strict=True)
    target = context["target"]
    chain = {"profile": DIRECT_PROFILE, "rules": DIRECT_RULES, "chain": view["genesis"],
             "fourthgraph": str(checkout), "root_outpoint": view["root_outpoint"], "view": context}
    if not window_only:
        wasm = SimpleNamespace(manifest=args.zone_manifest.resolve(strict=True), manifest_sha256=args.zone_manifest_sha256)
        records = decode(read_bounded(args.records, 64 * 1024))
        proof, policy, cut = (wasm_state(wasm, "prove_zone_record", records=records, key={"relative": relative, "kind": kind})
                              for relative, kind in (("www", "A"), ("@", "YNSOFFLINE"), ("www", "YNSDELEGATION")))

    def new_feed():
        feed = ConfirmedEvents(context["checkpoint"], checkout)
        feed.register_branch(context["headers"], context["transaction_counts"], target=target)
        if feed.target_height(target) != context["height"]:
            raise ValueError("settlement height differs from the approved header prefix")
        return feed

    with yns_namespace.approved_session(checkout):
        started = perf_counter()
        producer = new_feed()
        ids = {step: producer.ingest(event)["txid"] for step, event in events.items()}
        beef = export_beef_v1(producer, target=target, txids=list(ids.values()))
        compact = compact_coverage(blocks, [events["settle"]])
        produced_at = perf_counter()

        # The consumer starts from the same independently selected headers,
        # with no ingested name transactions from the producer's feed.
        consumer = new_feed()
        profile = compile_direct_fixed_profile(consumer, **_local_profile(chain["chain"], checkout))
        compiled_at = perf_counter()
        path = [ids["path_m"], ids["path_mo"]]
        point = {"txid": ids["settle"], "vout": 0}
        lease = verify_direct_fixed_source(beef, consumer, target=target, root_outpoint=view["root_outpoint"],
                                           label="mo", path_txids=path, lease_outpoint=point, profile=profile)
        if [item["operation"] for item in lease.receipts] != ["open", *(["bid"] * len(bids)), "settle"]:
            raise ValueError("verified lineage differs from the recorded auction operations")
        fields, _, _ = lease.lease_candidate(consumer, target=target)
        replayed_at = perf_counter()
        coverage = expand_coverage(compact, lease.lease_events())
        if verify_lease_coverage(lease, consumer, target=target, blocks=coverage)["status"] != "current":
            raise ValueError("matrix Lease is not current at settlement on the approved view")
        if window_only:
            if [item["txid"] for item in lease.receipts] != [ids[k] for k in ("open", *bids, "settle")]:
                raise ValueError("recorded transactions differ from verified auction lineage")
            return lease.receipts, target, context["height"]
        opened = _open_lease_record(wasm, fields["zone_root"], "www", "A", proof, (policy, cut))
        if opened["status"] != "current":
            raise ValueError("matrix requires the ordinary Zone of the current Lease")
        value = record_opening_value(opened["record"])
        verified_at = perf_counter()

    route = {"schema": LOOKUP_SCHEMA, "target": target, "path_txids": path, "lease_outpoint": point,
             "beef_b64": encode_bytes(beef), "blocks": compact, "proof": proof}
    payload = {"profile": DIRECT_PROFILE, "route": route, "policy": policy, "cut": cut}
    payload_bytes = json_bytes(payload)

    # The production verifier receives the normal payload and uses its
    # unchanged decoded context bound. This run performs no Overlay lookup.
    public = direct_verify(wasm, chain, "www.mo", "A", payload)
    expected = "record" if value is not None else "record_absent"
    within_limit = len(payload_bytes) <= MAX_CONTEXT_BYTES
    if (public["status"] != (expected if within_limit else "evidence_unavailable")
            or (within_limit and (public.get("value") != value or public["lease"]["lease_outpoint"] != point))):
        raise ValueError("public verifier did not apply the expected route outcome")

    sizes = {name: len(event["transaction_hex"]) // 2 for name, event in events.items()}
    source_raw = sum(sizes.values())
    result = {
        "scope": "offline matrix replay on independently approved regtest headers, excluding network and setup",
        "participants": len(bids) + 1,
        "bid_count": len(bids),
        "verified": {"target": target, "height": context["height"], "lease_outpoint": point,
                     "lease_status": "current", "record_status": expected, "value": value},
        "view_sha256": args.view_sha256,
        **corpus_sizes,
        "selected_view_context_bytes": len(json_bytes(context)),
        "source_event_count": len(events),
        "bid_raw_bytes": sum(sizes[name] for name in bids),
        "source_raw_transaction_bytes": source_raw,
        "source_bump_and_framing_bytes": len(beef) - source_raw,
        "source_beef_bytes": len(beef),
        "beef_sha256": sha256(beef).hexdigest(),
        "base64_beef_bytes": len(route["beef_b64"]),
        "settlement_raw_bytes": sizes["settle"],
        "currentness_raw_transaction_bytes": sum(len(raw) // 2 for block in coverage for raw in block["transactions"]),
        "currentness_compact_coverage_bytes": len(json_bytes(compact)),
        "decoded_context_bytes": len(payload_bytes),
        "decoded_context_sha256": sha256(payload_bytes).hexdigest(),
        "offline_compact_context_bytes": compact_context_bytes(payload_bytes),
        "online_context_limit_bytes": MAX_CONTEXT_BYTES,
        "public_verifier_status_without_http": public["status"],
    }
    if args.timings:
        result["local_sample_ms"] = {
            "produce_beef_and_coverage": round((produced_at - started) * 1000, 3),
            "prepare_view_and_compile_policy": round((compiled_at - produced_at) * 1000, 3),
            "verify_source": round((replayed_at - compiled_at) * 1000, 3),
            "verify_currentness_and_zone": round((verified_at - replayed_at) * 1000, 3),
        }
    return result


def main():
    sys.path[:0] = [str(ROOT / "python"), str(ROOT / "fourthgraph" / "namespace")]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True, help="one 4thGraph matrix trial directory")
    parser.add_argument("--view-sha256", required=True, help="independently approved view.json digest")
    parser.add_argument("--checkout", type=Path, required=True, help="pinned 4thGraph verifier checkout")
    parser.add_argument("--zone-manifest", type=Path, required=True)
    parser.add_argument("--zone-manifest-sha256", required=True)
    parser.add_argument("--records", type=Path, required=True, help="record array committed by the winning Zone")
    parser.add_argument("--timings", action="store_true", help="include single local timings")
    try:
        result = replay(parser.parse_args())
    except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError) as error:
        parser.exit(2, f"matrix replay failed: {error}\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
