"""Acquire replay inputs from the isolated direct-fixed regtest."""

from hashlib import sha256
import json

from .direct_fixed_bid import tx

SCHEMA = "fourthgraph.namespace.direct-fixed-evidence/1"
VIEW_SCHEMA = "fourthgraph.namespace.direct-fixed-view/1"
LIFECYCLE_SCHEMA = "fourthgraph.namespace.direct-fixed-lifecycle-evidence/1"
LIFECYCLE_VIEW_SCHEMA = "fourthgraph.namespace.direct-fixed-lifecycle-view/1"
RELEASE_SCHEMA = "fourthgraph.namespace.direct-fixed-release-evidence/1"
RELEASE_VIEW_SCHEMA = "fourthgraph.namespace.direct-fixed-release-view/1"
DELEGATION_SCHEMA = "fourthgraph.namespace.direct-fixed-delegation-evidence/1"
DELEGATION_VIEW_SCHEMA = "fourthgraph.namespace.direct-fixed-delegation-view/1"
SIGNED_DELEGATION_SCHEMA = "fourthgraph.namespace.direct-fixed-signed-delegation-evidence/1"
SIGNED_DELEGATION_VIEW_SCHEMA = "fourthgraph.namespace.direct-fixed-signed-delegation-view/1"
MAX_BYTES = 2 * 1024 * 1024
MAX_EXTENDED_BYTES = 4 * 1024 * 1024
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


def _evidence_blocks(rpc, *, checkpoint, rows, events, views, first_covered_height):
    if not rows or len(rows) != len(events) or set(events) != {row["operation"] for row in rows}:
        raise ValueError("incomplete fixture event evidence")
    targets = {view["height"]: view["target"] for view in views.values()}
    tip_height = max(targets, default=checkpoint["height"])
    if (not targets or len(targets) != len(views)
            or not checkpoint["height"] < first_covered_height <= min(targets)
            or tip_height > checkpoint["height"] + MAX_BLOCKS):
        raise ValueError("fixture branch exceeds the evidence height range")
    tip = targets[tip_height]
    if tip != rpc("getbestblockhash"):
        raise ValueError("node branch changed before fixture export")
    known = {row["txid"]: events[row["operation"]]["transaction_hex"] for row in rows}
    headers, counts, blocks = [], {}, []
    previous = checkpoint["block_hash"]
    for height in range(checkpoint["height"] + 1, tip_height + 1):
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
        if height in targets and block != targets[height]:
            raise ValueError("node branch changed at an exported view")
        if height >= first_covered_height:
            blocks.append({"header_hex": header_hex, "transactions": _block_transactions(rpc, txids, known)})
        previous = block
    if tip != rpc("getbestblockhash"):
        raise ValueError("node branch changed during fixture export")
    if any(event["block_hash"] not in counts for event in events.values()):
        raise ValueError("fixture event does not belong to the exported branch")
    return headers, counts, blocks


def _write_archive(path, view_out, archive, view, view_schema, max_bytes):
    raw = _encode(archive)
    if len(raw) > max_bytes:
        raise ValueError("fixture exceeds the evidence byte limit")
    _write_new(path, raw)
    if view_out is not None:
        _write_new(view_out, _encode({"schema": view_schema, **view}))
    return {"bytes": len(raw), "sha256": sha256(raw).hexdigest(), "views": view["views"]}


def export(rpc, path, *, genesis, checkpoint, rows, events, expiry, view_out=None):
    settled = next((row for row in rows if row["operation"] == "settle"), None)
    if settled is None or rows[-1]["operation"] not in ("settle", "renew"):
        raise ValueError("fixture requires a settlement and a supported Lease endpoint")
    endpoint = rows[-1]
    views = {"settlement": {"target": settled["block"], "height": settled["height"]}}
    schema, view_schema = SCHEMA, VIEW_SCHEMA
    if endpoint["operation"] == "renew":
        if endpoint["height"] <= settled["height"]:
            raise ValueError("renewed view must follow the settlement")
        schema, view_schema = LIFECYCLE_SCHEMA, LIFECYCLE_VIEW_SCHEMA
        views["renewed"] = {"target": endpoint["block"], "height": endpoint["height"]}
    views["expiry"] = expiry
    return _export_single(rpc, path, view_out, genesis, checkpoint, rows, events, views, schema, view_schema)


def export_release(rpc, path, view_out, *, genesis, checkpoint, rows, events):
    phases = {"settlement": "settle", "released": "release", "redelivered": "re_settle"}
    steps = {row["operation"]: row for row in rows}
    views = {phase: {"target": steps[name]["block"], "height": steps[name]["height"]}
             for phase, name in phases.items()}
    return _export_single(rpc, path, view_out, genesis, checkpoint, rows, events, views,
                          RELEASE_SCHEMA, RELEASE_VIEW_SCHEMA, max_bytes=MAX_EXTENDED_BYTES)


def _export_single(rpc, path, view_out, genesis, checkpoint, rows, events, views, schema, view_schema,
                   *, max_bytes=MAX_BYTES):
    headers, counts, blocks = _evidence_blocks(rpc, checkpoint=checkpoint, rows=rows, events=events,
                                               views=views, first_covered_height=views["settlement"]["height"])
    view = {
        "genesis": genesis,
        "checkpoint": checkpoint,
        "root_outpoint": {"txid": rows[0]["txid"], "vout": 0},
        "headers": headers,
        "transaction_counts": counts,
        "views": views,
    }
    archive = {
        "schema": schema,
        **view,
        "lease_outpoint": {"txid": rows[-1]["txid"], "vout": 0},
        "events": events,
        "blocks": blocks,
    }
    return _write_archive(path, view_out, archive, view, view_schema, max_bytes)


def export_delegation(rpc, path, view_out, *, genesis, checkpoint, rows, events, views, routes, zones,
                      signed=False):
    headers, counts, blocks = _evidence_blocks(rpc, checkpoint=checkpoint, rows=rows, events=events,
                                               views=views, first_covered_height=views["settlement"]["height"])
    view = {
        "genesis": genesis, "checkpoint": checkpoint, "root_outpoint": routes["parent"]["root_outpoint"],
        "headers": headers, "transaction_counts": counts, "views": views,
    }
    schema, view_schema = ((SIGNED_DELEGATION_SCHEMA, SIGNED_DELEGATION_VIEW_SCHEMA)
                           if signed else (DELEGATION_SCHEMA, DELEGATION_VIEW_SCHEMA))
    archive = {"schema": schema, **view, "routes": routes, "events": events,
               "blocks": blocks, "zones": zones}
    return _write_archive(path, view_out, archive, view, view_schema, MAX_EXTENDED_BYTES)
