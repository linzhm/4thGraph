"""Acquire replay inputs from the isolated direct-fixed regtest."""

from hashlib import sha256
import json

from .direct_fixed_bid import tx

SCHEMA = "fourthgraph.namespace.direct-fixed-evidence/1"
VIEW_SCHEMA = "fourthgraph.namespace.direct-fixed-view/1"
MAX_BYTES = 2 * 1024 * 1024
MAX_BLOCKS = 64
MAX_BLOCK_TRANSACTIONS = 32


def confirmed_event(rpc, raw, block, txids, txid):
    proof = json.loads(rpc("getmerkleproof2", block, txid, "true"))
    position = proof["index"]
    if (proof["target"] != block or proof["txOrId"] != raw.hex()
            or type(position) is not int or not 0 <= position < len(txids)
            or txids[position] != txid):
        raise ValueError("node proof does not bind the submitted transaction and position")
    return {
        "transaction_hex": proof["txOrId"],
        "block_hash": block,
        "position": position,
        "siblings": [node for node in proof["nodes"] if node != "*"],
    }


def _block_transactions(rpc, txids, known):
    transactions = []
    for txid in txids:
        raw_hex = known.get(txid)
        if raw_hex is None:
            raw_hex = rpc("getrawtransaction", txid, "false")
        if len(raw_hex) > MAX_BYTES:
            raise ValueError("fixture transaction exceeds the evidence limit")
        if tx.Transaction.parse(bytes.fromhex(raw_hex)).txid() != txid:
            raise ValueError("node transaction differs from its block entry")
        transactions.append(raw_hex)
    return transactions


def _encode(value):
    return (json.dumps(value, separators=(",", ":")) + "\n").encode("ascii")


def _write_new(path, raw):
    with path.open("xb") as output:
        output.write(raw)


def export(rpc, path, *, genesis, checkpoint, rows, events, expiry, view_out=None, coverage_start=None):
    settlement = {"target": rows[-1]["block"], "height": rows[-1]["height"]}
    first = settlement["height"] if coverage_start is None else coverage_start
    if not checkpoint["height"] < first <= settlement["height"] < expiry["height"] <= checkpoint["height"] + MAX_BLOCKS:
        raise ValueError("fixture branch exceeds the evidence height range")
    if set(events) != {row["operation"] for row in rows}:
        raise ValueError("incomplete fixture event evidence")
    known = {row["txid"]: events[row["operation"]]["transaction_hex"] for row in rows}
    headers, counts, blocks = [], {}, []
    previous = checkpoint["block_hash"]
    for height in range(checkpoint["height"] + 1, expiry["height"] + 1):
        block = rpc("getblockhash", height)
        header_hex = rpc("getblockheader", block, "false")
        header = bytes.fromhex(header_hex)
        if len(header) != 80 or tx.hash256(header)[::-1].hex() != block or header[4:36][::-1].hex() != previous:
            raise ValueError("node headers do not connect to the fixture checkpoint")
        info = json.loads(rpc("getblock", block, 1))
        txids = info["tx"]
        if info["height"] != height or not 0 < len(txids) <= MAX_BLOCK_TRANSACTIONS:
            raise ValueError("unexpected fixture block height or transaction count")
        headers.append(header_hex)
        counts[block] = len(txids)
        if height >= first:
            if height == settlement["height"] and block != settlement["target"]:
                raise ValueError("node branch changed at settlement")
            blocks.append({"header_hex": header_hex, "transactions": _block_transactions(rpc, txids, known)})
        previous = block
    if previous != expiry["target"] or previous != rpc("getbestblockhash"):
        raise ValueError("node branch changed during fixture export")
    if any(event["block_hash"] not in counts for event in events.values()):
        raise ValueError("fixture event does not belong to the exported branch")
    view = {
        "genesis": genesis,
        "checkpoint": checkpoint,
        "root_outpoint": {"txid": rows[0]["txid"], "vout": 0},
        "headers": headers,
        "transaction_counts": counts,
        "views": {"settlement": settlement, "expiry": expiry},
    }
    archive = {
        "schema": SCHEMA,
        **view,
        "lease_outpoint": {"txid": rows[-1]["txid"], "vout": 0},
        "events": events,
        "blocks": blocks,
    }
    raw = _encode(archive)
    if len(raw) > MAX_BYTES:
        raise ValueError("fixture exceeds the evidence byte limit")
    _write_new(path, raw)
    if view_out is not None:
        _write_new(view_out, _encode({"schema": VIEW_SCHEMA, **view}))
    return {"bytes": len(raw), "sha256": sha256(raw).hexdigest(), "views": view["views"]}
