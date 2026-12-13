"""Check a YNS lease against a caller's independent BSV node."""

import json
from decimal import Decimal, InvalidOperation
from subprocess import SubprocessError

from yns_beef import _feed_operation, verify_beef_v1
from yns_bsv_coverage import REQUEST_SCHEMA, _hash_bytes, _verify_coverage
from yns_gossip import _display_hash
from yns_fourthgraph import _hex, _integer
from yns_lease_lineage import LeaseSourceVerifier
from yns_namespace import approved_session


SATOSHIS_PER_BSV = 100_000_000
MAX_RPC_BYTES = 65_536
MAX_SIGNED_VOUT = (1 << 31) - 1


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON-RPC field")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError(f"invalid JSON number {value}")


def _decode_reply(raw, request_id):
    if not isinstance(raw, (bytes, str)) or len(raw) > MAX_RPC_BYTES:
        raise ValueError("expected a bounded raw JSON-RPC response")
    reply = json.loads(
        raw, parse_float=Decimal, parse_constant=_reject_constant, object_pairs_hook=_unique_object,
    )
    if (not isinstance(reply, dict) or not {"id", "result", "error"} <= reply.keys()
            or reply["id"] != request_id or reply["error"] is not None):
        raise ValueError("invalid gettxout RPC response")
    return reply["result"]


def _satoshis(value, maximum):
    if type(value) is int:
        return _integer("coin amount", value * SATOSHIS_PER_BSV, maximum)
    if type(value) is not Decimal or not value.is_finite() or value.as_tuple().exponent < -8:
        raise ValueError("coin amount must be an exact JSON number with satoshi precision")
    if not 0 <= value <= maximum // SATOSHIS_PER_BSV:
        raise ValueError("coin amount is outside the money range")
    if value == 0:
        return 0
    numerator, denominator = value.as_integer_ratio()
    return numerator * SATOSHIS_PER_BSV // denominator


def _probe_node(get_rpc, outpoint, *, target, height, confirmed_height, script, amount, max_money):
    txid, vout = outpoint["txid"], outpoint["vout"]
    # BSV's RPC reads the output index as a signed 32-bit integer.
    rpc_vout = vout if vout <= MAX_SIGNED_VOUT else vout - (1 << 32)
    request = {
        "jsonrpc": "1.0",
        "id": f"yns:{target}:{txid}:{vout}",
        "method": "gettxout",
        "params": [txid, rpc_vout, False],
    }
    try:
        raw = get_rpc(request)
    except (OSError, SubprocessError):
        return "node_unavailable"
    try:
        result = _decode_reply(raw, request["id"])
        if result is None:
            return "outpoint_not_observed"
        if not isinstance(result, dict):
            return "node_response_invalid"
        block_hash = _display_hash("node best block", result["bestblock"])
        if block_hash != target:
            return "node_tip_mismatch"

        confirmations = _integer("outpoint confirmations", result["confirmations"], height + 1)
        if confirmations == 0:
            return "node_outpoint_mismatch"
        if confirmed_height is not None and height + 1 - confirmations != confirmed_height:
            return "node_outpoint_mismatch"
        reported_script = _hex("confirmed output script", result["scriptPubKey"]["hex"])
        reported_amount = _satoshis(result["value"], max_money)
        if reported_script != script or reported_amount != amount:
            return "node_outpoint_mismatch"
    except (InvalidOperation, KeyError, RecursionError, TypeError, ValueError):
        return "node_response_invalid"
    return None


def observe_current(index, target, *, get_rpc):
    """Check the currentness of one already authenticated lease lineage.

    The caller selects the header view and supplies a trusted, independent
    get_rpc(request) transport returning raw JSON-RPC bytes or text. A BSV
    gettxout(..., false) result binds its unspent coin to bestblock from the
    same confirmed CoinsDB view. A null result omits the bestblock. It does
    not establish name absence or provide the spending transaction.
    """
    target = _display_hash("observation target", target)
    view, lease, probe = None, None, None
    with approved_session(index._checkout):
        try:
            view = index.view(target)
            lease = view["lease"]
        except ValueError:
            reason = "gossip_view_unavailable"
        else:
            if lease is None:
                reason = "no_qualified_successor"
            elif view["target_height"] >= lease["expiry_height"]:
                reason = "observed_lease_expired"
            else:
                lock = index.payments.p2pk_lock(_hex("lease owner", lease["owner"]))
                confirmed = index.target_height(view["applied"][-1]["block_hash"]) if view["applied"] else None
                probe = {"outpoint": lease["outpoint"], "target": target, "height": view["target_height"],
                         "confirmed_height": confirmed, "script": lock, "amount": lease["satoshis"],
                         "max_money": index.tx.MAX_MONEY}
    if probe is not None:
        reason = _probe_node(get_rpc, **probe)
    return {
        "status": "current" if reason is None else "evidence_unavailable",
        "currentness": "tip_matched_node_observation" if reason is None else "evidence_unavailable",
        "target": target,
        "target_height": None if view is None else view["target_height"],
        "lease": lease if reason is None else None,
        "observed_status": None if view is None else view["status"],
        "observed_outpoint": None if lease is None else lease["outpoint"],
        "reason": reason,
    }


def observe_verified_lease(verifier, feed, *, target, get_rpc):
    """Observe the locally verified Lease candidate at the independently selected tip."""
    target = _display_hash("observation target", target)
    with approved_session(feed._checkout):
        height = feed.target_height(target)
        lease, output, (confirmed, _) = verifier.lease_candidate(feed, target=target)
        outpoint = lease["lease_outpoint"]
        max_money = feed.tx.MAX_MONEY
    if height >= lease["expiry_height"]:
        reason = "observed_lease_expired"
    else:
        reason = _probe_node(get_rpc, outpoint, target=target, height=height, confirmed_height=confirmed,
                             script=output.script, amount=output.value, max_money=max_money)
    return {
        "status": "current" if reason is None else "evidence_unavailable",
        "currentness": "tip_matched_node_observation" if reason is None else "evidence_unavailable",
        "target": target, "target_height": height,
        "lease": lease if reason is None else None,
        "observed_status": "qualified_lease", "observed_outpoint": outpoint,
        "reason": reason,
    }


def observe_lease_current(payload, feed, *, target, root_outpoint, final_outpoint, program, lease, get_rpc):
    """Verify a cold Lease source and observe its exact output using caller-selected RPC."""
    with approved_session(feed._checkout):
        verifier = LeaseSourceVerifier(root_outpoint=root_outpoint, program=program, lease=lease)
        verifier.advance(payload, feed, target=target, final_outpoint=final_outpoint)
    return observe_verified_lease(verifier, feed, target=target, get_rpc=get_rpc)


@_feed_operation
def verify_lease_spend(verifier, feed, *, target, spending_beef):
    """Verify point evidence of an actual spend, irrespective of its YNS successor."""
    target = _display_hash("spend target", target)
    lease, _, creation = verifier.lease_candidate(feed, target=target)
    events = verify_beef_v1(spending_beef, feed, target=target)
    if len(events) != 1:
        raise ValueError("a spend proof must contain exactly one confirmed transaction")
    event = events[0]
    if (feed.target_height(event["block_hash"]), event["position"]) <= creation:
        raise ValueError("claimed spend must follow the Lease creation")
    spending = feed.tx.Transaction.parse(bytes.fromhex(event["transaction_hex"]))
    outpoint = lease["lease_outpoint"]
    txid = _hash_bytes("Lease txid", outpoint["txid"])
    matches = [i for i, txin in enumerate(spending.inputs) if (txin.txid, txin.vout) == (txid, outpoint["vout"])]
    if len(matches) != 1:
        raise ValueError("transaction must spend the actual Lease output once")
    return {
        "status": "spent", "currentness": "verified_spend_inclusion",
        "target": target, "target_height": feed.target_height(target), "observed_outpoint": outpoint, "lease": None,
        "spend": {"outpoint": outpoint, "block_hash": event["block_hash"], "transaction_index": event["position"],
                  "spending_txid": spending.txid(), "input_index": matches[0]},
    }


@_feed_operation
def verify_lease_coverage(verifier, feed, *, target, blocks, allow_last_in_block=False):
    """Verify all spends of one locally authenticated Lease up to a selected tip.

    The feed supplies a selected native-valid branch and independently
    authenticated transaction counts. Any source may deliver the block bodies.
    The range starts in the creation block to include same-block spending.
    When enabled, an authenticated creation at the last transaction position
    allows the range to start at the next block, with the creation block as
    its anchor. Native-valid transaction order rules out an earlier spend.
    """
    target = _display_hash("coverage target", target)
    height = feed.target_height(target)
    lease, _, creation = verifier.lease_candidate(feed, target=target)
    outpoint = lease["lease_outpoint"]
    coverage = _lease_coverage(feed, target, creation, blocks, [outpoint], allow_last_in_block=allow_last_in_block)
    spends = coverage["spends"]
    if spends:
        status = "spent"
    elif height >= lease["expiry_height"]:
        status = "expired"
    else:
        status = "current"
    return {
        "status": status, "currentness": "verified_transaction_coverage",
        "target": target, "target_height": height, "observed_outpoint": outpoint,
        "lease": lease if status == "current" else None, "spends": spends,
    }


def _lease_coverage(feed, target, creation, blocks, tracked_outpoints, *, allow_last_in_block, on_block=None):
    height = feed.target_height(target)
    confirmed, position = creation
    first = confirmed
    if isinstance(blocks, list) and len(blocks) == height - confirmed + 1:
        anchor = feed.block_at_height(target, confirmed - 1)
    elif allow_last_in_block is True and isinstance(blocks, list) and len(blocks) == height - confirmed:
        anchor, header = feed.header_at_height(target, confirmed)
        if type(position) is not int or position != header.transaction_count - 1:
            raise ValueError("coverage may omit the creation block only when the Lease is created last")
        first += 1
    else:
        raise ValueError("coverage must include every block from Lease creation through the target")
    counts = {}
    for block_height in range(first, height + 1):
        block_hash, header = feed.header_at_height(target, block_height)
        counts[block_hash] = header.transaction_count
    return _verify_coverage({"schema": REQUEST_SCHEMA, "tracked_outpoints": tracked_outpoints, "blocks": blocks},
                            feed.tx, target=target, transaction_counts=counts, anchor=anchor, on_block=on_block)
