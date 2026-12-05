"""Replay a payment proof and an attributed spend observation against a pinned snapshot."""

import argparse
from hashlib import sha256
from pathlib import Path
import re

from fourthgraph.bsv.transaction import hash256
from fourthgraph.cli.io import parse_document, print_json


def _read_document(path, fields):
    with Path(path).open("rb") as stream:
        raw = stream.read(16 * 1024 * 1024 + 1)
    if len(raw) > 16 * 1024 * 1024:
        raise ValueError("chain evidence document exceeds 16 MiB")
    document = parse_document(raw)
    _fields(document, "schema_version", *fields)
    if type(document["schema_version"]) is not int or document["schema_version"] != 1:
        raise ValueError("unsupported chain evidence document version")
    return document, sha256(raw).hexdigest()


def _fields(value, *fields):
    if not isinstance(value, dict) or value.keys() != set(fields):
        raise ValueError(f"expected fields {', '.join(fields)}")


def _hex(value, size, field):
    if not isinstance(value, str) or len(value) != 2 * size or not re.fullmatch(r"[0-9a-f]+", value):
        raise ValueError(f"{field} must be {size} bytes of lowercase hex")
    return bytes.fromhex(value)


def _integer(value, minimum, field):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{field} must be an integer >= {minimum}")
    return value


def _label(value, field):
    if not isinstance(value, str) or not value or value.strip() != value:
        raise ValueError(f"{field} must be a nonempty string")
    return value


def _txid(outpoint):
    if not isinstance(outpoint, str) or not re.fullmatch(r"[0-9a-f]{64}:(0|[1-9][0-9]{0,9})", outpoint):
        raise ValueError("outpoint must be a display-order lowercase txid:vout")
    txid, index = outpoint.split(":")
    if int(index) >= 2**32:
        raise ValueError("outpoint vout exceeds u32")
    return bytes.fromhex(txid)[::-1]


def _adopt(policy, snapshot, digest):
    if snapshot["network"] != policy["network"]:
        return {}, "network_mismatch"
    if digest != policy["snapshot_sha256"]:
        return {}, "snapshot_digest_mismatch"
    rows = snapshot["headers"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("snapshot headers must be a nonempty array")
    blocks = {}
    previous = None
    for height, row in enumerate(rows, policy["anchor_height"]):
        _fields(row, "header", "tx_count")
        header = _hex(row["header"], 80, "header")
        count = _integer(row["tx_count"], 1, "tx_count")
        if count >= 2**64:
            raise ValueError("tx_count exceeds u64")
        block = hash256(header)[::-1].hex()
        if block in blocks:
            return {}, "duplicate_header"
        if previous is None:
            if block != policy["anchor"]:
                return {}, "anchor_mismatch"
        elif header[4:36] != bytes.fromhex(previous)[::-1]:
            return {}, "header_link_mismatch"
        blocks[block] = (height, header[36:68], count)
        previous = block
    return blocks, None


def _merkle_root(leaf, position, width, siblings):
    if position >= width:
        return None
    iterator = iter(siblings)
    while width > 1:
        if (position ^ 1) < width:
            sibling = next(iterator, None)
            if sibling is None or sibling == leaf:
                return None
        else:
            sibling = leaf
        leaf = hash256(sibling + leaf if position % 2 else leaf + sibling)
        position //= 2
        width = (width + 1) // 2
    return leaf if next(iterator, None) is None else None


def _observation(path, policy, tip, outpoint):
    if path is None:
        return {"status": "unknown", "reason": "observation_missing"}
    document, digest = _read_document(path, ("network", "source", "tip", "outpoints"))
    source = _label(document["source"], "observation source")
    observed_tip = _hex(document["tip"], 32, "observation tip").hex()
    report = {"status": "unknown", "source": source, "sha256": digest, "tip": observed_tip}
    if document["network"] != policy["network"]:
        return {**report, "reason": "observation_network_mismatch"}
    if source != policy["observation_source"]:
        return {**report, "reason": "observation_source_mismatch"}
    if observed_tip != tip:
        return {**report, "reason": "observation_tip_mismatch"}
    outpoints = document["outpoints"]
    if not isinstance(outpoints, dict):
        raise ValueError("observation outpoints must be an object")
    for key, state in outpoints.items():
        _txid(key)
        if state not in ("unspent", "spent"):
            raise ValueError("outpoint observation must be unspent or spent")
    if outpoint not in outpoints:
        return {**report, "reason": "outpoint_missing"}
    return {**report, "status": outpoints[outpoint], "scope": "adopted_tip"}


def check(policy_path, snapshot_path, proof_path, outpoint, *, observations_path=None):
    """Check one selected outpoint against an independently approved snapshot."""
    txid = _txid(outpoint)
    policy, policy_digest = _read_document(policy_path, (
        "network", "anchor", "anchor_height", "snapshot_sha256", "min_confirmations", "observation_source",
    ))
    _label(policy["network"], "policy network")
    _label(policy["observation_source"], "policy observation source")
    _hex(policy["anchor"], 32, "anchor")
    _hex(policy["snapshot_sha256"], 32, "snapshot digest")
    _integer(policy["anchor_height"], 0, "anchor height")
    minimum = _integer(policy["min_confirmations"], 1, "minimum confirmations")
    snapshot, snapshot_digest = _read_document(snapshot_path, ("network", "headers"))
    proof, proof_digest = _read_document(proof_path, ("block", "index", "siblings"))
    block = _hex(proof["block"], 32, "proof block").hex()
    index = _integer(proof["index"], 0, "proof index")
    if not isinstance(proof["siblings"], list) or len(proof["siblings"]) > 64:
        raise ValueError("proof siblings must be an array of at most 64 hashes")
    siblings = [_hex(value, 32, "proof sibling")[::-1] for value in proof["siblings"]]

    report = {
        "schema_version": 1,
        "network": policy["network"],
        "outpoint": outpoint,
        "policy_sha256": policy_digest,
        "headers": {"snapshot_sha256": snapshot_digest},
        "inclusion": {"block": block, "proof_sha256": proof_digest, "txid": txid[::-1].hex()},
        "confirmations": {"status": "unknown", "required": minimum},
    }
    headers, failure = _adopt(policy, snapshot, snapshot_digest)
    if failure:
        report["headers"].update(status="rejected", reason=failure)
        report["inclusion"].update(status="unknown", reason="no_adopted_tip")
        report["spend"] = {"status": "unknown", "reason": "no_adopted_tip"}
        return report

    tip = next(reversed(headers))
    tip_height = headers[tip][0]
    report["headers"].update(
        status="adopted", basis="pinned_snapshot", tip=tip, height=tip_height,
        anchor=policy["anchor"], anchor_height=policy["anchor_height"],
    )
    report["spend"] = _observation(observations_path, policy, tip, outpoint)
    if block not in headers:
        report["inclusion"].update(status="unknown", reason="block_outside_snapshot")
        return report

    height, root, count = headers[block]
    if _merkle_root(txid, index, count, siblings) != root:
        report["inclusion"].update(status="rejected", reason="merkle_proof_mismatch")
        return report
    report["inclusion"].update(status="included", height=height)
    confirmations = tip_height - height + 1
    report["confirmations"].update(
        status="met" if confirmations >= minimum else "insufficient", count=confirmations,
    )
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(prog="4thgraph cpn verify-chain-evidence", description=__doc__)
    parser.add_argument("--policy", required=True, help="reviewer-approved snapshot and confirmation policy")
    parser.add_argument("--snapshot", required=True, help="block headers and transaction counts pinned by the policy")
    parser.add_argument("--proof", required=True, help="payment transaction Merkle proof")
    parser.add_argument("--outpoint", required=True, help="reviewer-selected payment txid:vout")
    parser.add_argument("--observations", help="independently acquired outpoint observations")
    args = parser.parse_args(argv)
    try:
        report = check(args.policy, args.snapshot, args.proof, args.outpoint, observations_path=args.observations)
    except (OSError, RecursionError, ValueError) as error:
        print_json({"status": "input_error", "reason": str(error)})
        return 2
    print_json(report)
    return 0 if report["confirmations"]["status"] == "met" else 1
