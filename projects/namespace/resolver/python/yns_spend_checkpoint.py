"""Prepare a shared spend checkpoint from a verified BSV block range."""

from yns_bsv_coverage import REQUEST_SCHEMA, _tracked_outpoints, _verify_coverage
from yns_beef import _feed_operation
from yns_gossip import _display_hash


@_feed_operation
def prepare_spend_checkpoint(feed, *, chain, anchor, target, blocks, outpoints):
    """Return the SMT request for all real inputs in `(anchor, target]`.

    The caller supplies a ConfirmedEvents feed populated with independently
    accepted native-valid headers and transaction counts on the named chain.
    The block provider may be untrusted. The entire ordered range, including
    each block's authenticated transaction count and Merkle root, must verify
    before any spend data is returned. Caller-supplied outpoints select proof
    keys only; they cannot filter this commitment's spend set.

    The anchor is exclusive. Queries must independently authenticate their
    output creation and establish that the range covers its creation block.
    This prepares a request, never a proof of chain selection or completeness
    for a checkpoint built from any other request.
    """
    chain = _display_hash("checkpoint chain", chain)
    anchor = _display_hash("checkpoint anchor", anchor)
    target = _display_hash("checkpoint target", target)
    anchor_height = feed.target_height(anchor)
    target_height = feed.target_height(target)
    if anchor_height > target_height or feed.block_at_height(target, anchor_height) != anchor:
        raise ValueError("checkpoint anchor is outside the selected target branch")
    if not isinstance(blocks, list) or len(blocks) != target_height - anchor_height:
        raise ValueError("checkpoint blocks must cover every height after the anchor through the target")

    _tracked_outpoints(outpoints)
    keys = [{"txid": row["txid"].lower(), "vout": row["vout"]} for row in outpoints]
    selected_heights = {}
    counts = {}
    for height in range(anchor_height + 1, target_height + 1):
        block_hash, header = feed.header_at_height(target, height)
        selected_heights[block_hash] = height
        counts[block_hash] = header.transaction_count
    verified = _verify_coverage(
        {"schema": REQUEST_SCHEMA, "blocks": blocks, "tracked_outpoints": []},
        feed.tx, target=target, transaction_counts=counts, anchor=anchor, include_all_spends=True,
    )
    spends = []
    for item in verified["spends"]:
        at = {"height": selected_heights[item["block_hash"]], "transaction_index": item["transaction_index"]}
        spends.append({"outpoint": item["outpoint"], "at": at})
    return {
        "command": "prove_spend_checkpoint",
        "coverage": {"chain": chain, "anchor": anchor, "anchor_height": anchor_height,
                     "target": target, "target_height": target_height},
        "spends": spends,
        "outpoints": keys,
    }
