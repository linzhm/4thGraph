#!/usr/bin/env python3
"""Prepare V8 provenance inputs from an independently approved regtest corpus."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from struct import pack
import sys

from replay_direct_auction_matrix import read_matrix

ROOT = Path(__file__).resolve().parents[1]
LABEL = b"mo"
JOURNAL_TAG = b"YNSDIR08"


def _frame(event):
    raw = bytes.fromhex(event["transaction_hex"])
    return pack("<I", len(raw)) + raw


def _seed(public, label, path, opening):
    prefix = public[216:] + public[:204] + bytes([len(label)]) + label + pack("<H", len(path))
    return prefix + b"".join(_frame(event) for event in path) + _frame(opening)


def _witnesses(public, events, bids, step_size):
    seed = _seed(public, LABEL, (events["path_m"], events["path_mo"]), events["open"])
    chunks = [bids[i:i + step_size] for i in range(0, len(bids), step_size)] or [[]]
    for index, chunk in enumerate(chunks):
        tail = pack("<H", len(chunk)) + b"".join(_frame(events[name]) for name in chunk)
        tail += b"\x01" + _frame(events["settle"]) if index == len(chunks) - 1 else b"\x00"
        yield (seed if index == 0 else b"") + tail


def _journal(image, public, opening, pair, lease, free, quote, gate):
    # The expected output is independently reconstructed by the native replay.
    return (JOURNAL_TAG + image + public[:140] + opening + pair
            + bytes.fromhex(lease["lease_outpoint"]["txid"])[::-1]
            + bytes.fromhex(lease["round_id"] + lease["owner_hash"] + lease["zone_root"])
            + pack("<Q", quote) + bytes(36) + public[140:204] + free + public[204:] + pack("<I", gate))


def prepare(args):
    from bsv_direct_compact import public_context
    from bsv_direct_lookup import DIRECT_RULES, _local_profile
    from bsv_zone_io import json_bytes
    from yns_beef import export_beef_v1
    from yns_direct_fixed_source import DIRECT_FIXED_REVISION, compile_direct_fixed_profile, verify_direct_fixed_source
    from yns_gossip import ConfirmedEvents
    from yns_outpoint_observation import verify_lease_coverage
    import yns_namespace

    yns_namespace.FOURTHGRAPH_REVISION = DIRECT_FIXED_REVISION
    view, context, events, bids, blocks, _ = read_matrix(args.corpus, args.view_sha256)
    checkout = args.checkout.resolve(strict=True)
    target = context["target"]
    image = bytes.fromhex(args.image_id)
    if len(image) != 32 or image.hex() != args.image_id:
        raise ValueError("expected a 32-byte lowercase guest image identifier")

    with yns_namespace.approved_session(checkout):
        feed = ConfirmedEvents(context["checkpoint"], checkout)
        feed.register_branch(context["headers"], context["transaction_counts"], target=target)
        ids = {name: feed.ingest(event)["txid"] for name, event in events.items()}
        beef = export_beef_v1(feed, target=target, txids=list(ids.values()))
        profile = compile_direct_fixed_profile(feed, **_local_profile(view["genesis"], checkout))
        from namespace_project.direct_fixed_bid import _pair_state
        from namespace_project.direct_fixed_source import TERM_FIXTURE
        proof = verify_direct_fixed_source(beef, feed, target=target, root_outpoint=view["root_outpoint"],
                                           label=LABEL.decode(), path_txids=[ids["path_m"], ids["path_mo"]],
                                           lease_outpoint={"txid": ids["settle"], "vout": 0}, profile=profile)
        expected_steps = [("open", ids["open"]), *(("bid", ids[name]) for name in bids), ("settle", ids["settle"])]
        if [(row["operation"], row["txid"]) for row in proof.receipts] != expected_steps:
            raise ValueError("matrix stages differ from the authenticated input chain")
        lease, _, (height, _) = proof.lease_candidate(feed, target=target)
        coverage = verify_lease_coverage(proof, feed, target=target, blocks=blocks)
        if height != context["height"] or coverage["status"] != "current":
            raise ValueError("expected a current delivery at the approved settlement target")

        opening = feed.tx.Transaction.parse(bytes.fromhex(events["open"]["transaction_hex"]))
        free = opening.inputs[0]
        pair_name = bids[-1] if bids else "open"
        pair = feed.tx.Transaction.parse(bytes.fromhex(events[pair_name]["transaction_hex"]))
        _, quote, gate = _pair_state(pair, profile._auction)
        public = public_context(view["genesis"], view["root_outpoint"], profile, TERM_FIXTURE, feed.tx)
        journal = _journal(image, public, opening.txid_wire(), pair.txid_wire(), lease, free.outpoint(), quote, gate)

        anchors = {}
        for name in dict.fromkeys(("open", pair_name, "settle")):
            event = events[name]
            block_height = feed.target_height(event["block_hash"])
            _, header = feed.header_at_height(target, block_height)
            anchors[name] = {"txid": ids[name], "height": block_height, "block_hash": event["block_hash"],
                             "position": event["position"], "transaction_count": header.transaction_count,
                             "siblings": event["siblings"]}
        settlement = anchors["settle"]
        last_in_block = settlement["position"] == settlement["transaction_count"] - 1
        if last_in_block:
            short = verify_lease_coverage(proof, feed, target=target, blocks=[], allow_last_in_block=True)
            if coverage != short:
                raise ValueError("last-in-block coverage differs from the full creation block")

    if len(public) != 280 or len(journal) != 584:
        raise ValueError("unexpected V8 context or journal size")
    files = {"context.bin": public, "expected.journal": journal, "image-id.bin": image,
             "anchors.json": json_bytes(anchors)}
    for index, witness in enumerate(_witnesses(public, events, bids, args.bids_per_step)):
        files[f"step-{index:02d}.bin"] = witness
    args.output.mkdir()
    for name, raw in files.items():
        (args.output / name).write_bytes(raw)
    result = {"profile": "yns.direct-fixed-provenance-v8-fixture", "rules": DIRECT_RULES,
              "view_sha256": args.view_sha256, "root": view["root_outpoint"], "label": LABEL.decode(),
              "free": {"txid": free.txid[::-1].hex(), "vout": free.vout}, "settlement": lease,
              "bids": len(bids), "earliest_delivery_height": gate,
              "coverage_at_delivery": {"required_blocks": 0 if last_in_block else 1,
                                       "creation_block_raw_bytes": sum(len(raw) // 2 for raw in blocks[0]["transactions"])},
              "files": {name: {"bytes": len(raw), "sha256": sha256(raw).hexdigest()} for name, raw in files.items()}}
    (args.output / "manifest.json").write_bytes(json_bytes(result))
    return result


def main():
    sys.path[:0] = [str(ROOT / "python"), str(ROOT / "fourthgraph" / "namespace")]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--view-sha256", required=True, help="independently approved matrix view digest")
    parser.add_argument("--checkout", type=Path, required=True, help="pinned 4thGraph verifier checkout")
    parser.add_argument("--image-id", required=True, help="approved guest identifier or native-test placeholder")
    parser.add_argument("--bids-per-step", type=int, default=32)
    parser.add_argument("output", type=Path, help="new fixture directory")
    args = parser.parse_args()
    if not 1 <= args.bids_per_step <= 32:
        parser.error("--bids-per-step must be in 1..32")
    try:
        result = prepare(args)
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.exit(2, f"provenance fixture rejected: {error}\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
