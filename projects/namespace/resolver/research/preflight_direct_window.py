"""Offline, initial-round direct pair timing at a pinned branch tip."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from replay_direct_auction_matrix import OFFLINE_MATRIX_BYTES, VIEW_SCHEMA


def _check_pair(feed, chain, target, quote, blocks, window):
    from yns_spend_checkpoint import prepare_spend_checkpoint

    pair = [{"txid": quote["txid"], "vout": i} for i in (0, 1)]
    anchor = feed.block_at_height(target, quote["height"] - 1)
    checked = prepare_spend_checkpoint(feed, chain=chain, anchor=anchor, target=target,
                                       blocks=blocks, outpoints=pair)
    if any(item["outpoint"] in pair for item in checked["spends"]):
        raise ValueError("selected auction pair already spent")
    height = feed.target_height(target)
    earliest = quote["height"] + window + 1
    return {"candidate_status": "time_condition_met" if height + 1 >= earliest else "not_due",
            "next_height": height + 1, "earliest_settle": earliest, "pair": pair}


def preflight(args, result, previous, window):
    """Use the same previous bytes as prepare_settle and DirectAuctionWasm.construct_settle."""
    import yns_namespace
    from bsv_direct_lookup import _local_profile
    from bsv_zone_io import decode, read_bounded
    from yns_beef import export_beef_v1
    from yns_direct_fixed_source import DIRECT_FIXED_REVISION, compile_direct_fixed_profile, verify_direct_quotes
    from yns_gossip import ConfirmedEvents

    raw = read_bounded(args.corpus / "view.json", 1024 * 1024)
    if sha256(raw).hexdigest() != args.view_sha256:
        raise ValueError("unapproved view digest")
    view = decode(raw)
    if view["schema"] != VIEW_SCHEMA:
        raise ValueError("expected direct matrix view")
    rows = read_bounded(args.quotes, OFFLINE_MATRIX_BYTES).splitlines()
    if len(rows) < 4:
        raise ValueError("missing Path or OPEN")
    checkout = args.checkout.resolve(strict=True)
    yns_namespace.FOURTHGRAPH_REVISION = DIRECT_FIXED_REVISION
    with yns_namespace.approved_session(checkout):
        feed = ConfirmedEvents(view["checkpoint"], checkout)
        endpoint = feed.tx.hash256(bytes.fromhex(view["headers"][-1]))[::-1].hex()
        feed.register_branch(view["headers"], view["transaction_counts"], target=endpoint)
        feed.target_height(args.target)
        ids = []
        for i, row in enumerate(rows):
            event = decode(row)
            expected = ("root", "path_m", "path_mo", "open", "bid")[i] if i < 5 else f"bid_{i-3}"
            if event.pop("operation") != expected:
                raise ValueError("expected Path and quotes only")
            ids.append(feed.ingest(event)["txid"])
        if feed.tx.hash256(previous)[::-1].hex() != ids[-1]:
            raise ValueError("wrong requested auction pair")
        payload = export_beef_v1(feed, target=args.target, txids=ids)
        profile = compile_direct_fixed_profile(feed, **_local_profile(view["genesis"], checkout))
        receipts = verify_direct_quotes(payload, feed, target=args.target, root_outpoint=view["root_outpoint"],
                                        label="mo", path_txids=ids[1:3], quote_txids=ids[3:], profile=profile)
        result.update(target=args.target, quote=receipts[-1], view_sha256=args.view_sha256)
        blocks = decode(read_bounded(args.coverage, OFFLINE_MATRIX_BYTES))
        return _check_pair(feed, view["genesis"], args.target, receipts[-1], blocks, window)


def main(argv, window):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("corpus", "checkout", "quotes", "coverage", "previous-hex"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("view-sha256", "target"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args(argv)
    result = {"scope": "offline_pair_preflight", "production": False, "consensus_enforcement": "unverified"}
    try:
        from bsv_zone_io import read_bounded

        previous = bytes.fromhex(read_bounded(args.previous_hex, OFFLINE_MATRIX_BYTES).decode("ascii"))
        result.update(preflight(args, result, previous, window))
    except (ValueError, TypeError, KeyError, IndexError, OSError, subprocess.SubprocessError) as error:
        print(json.dumps(dict(result, candidate_status="insufficient_evidence", reason=str(error))))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0 if result["candidate_status"] == "time_condition_met" else 1
