"""Read offline chain evidence documents and report the shared replay result."""

import argparse
from binascii import Error as HexError, unhexlify
from hashlib import sha256
from pathlib import Path
import re

from fourthgraph.bsv.transaction import Outpoint, Transaction, hash256
from fourthgraph.cli.io import parse_document, print_json
from fourthgraph.replay.chain_evidence import (
    ChainPolicy, HeaderSnapshot, MerkleProof, OutpointObservation, replay_chain_evidence,
)


MAX_INPUT_BYTES = 16 * 1024 * 1024
MAX_U32 = (1 << 32) - 1


def _read_bytes(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        raise ValueError("chain evidence input exceeds 16 MiB")
    return raw


def _fields(value, *fields):
    if not isinstance(value, dict) or value.keys() != set(fields):
        raise ValueError(f"expected fields {', '.join(fields)}")


def _read_document(path, *fields):
    raw = _read_bytes(path)
    document = parse_document(raw)
    _fields(document, "schema_version", *fields)
    if type(document["schema_version"]) is not int or document["schema_version"] != 1:
        raise ValueError("unsupported chain evidence document version")
    return document, sha256(raw).hexdigest()


def _hex(value, size, field):
    if not isinstance(value, str) or len(value) != 2 * size or not re.fullmatch(r"[0-9a-f]+", value):
        raise ValueError(f"{field} must be {size} bytes of lowercase hex")
    return bytes.fromhex(value)


def _wire_hash(value, field):
    return _hex(value, 32, field)[::-1]


def _display(value):
    return value[::-1].hex() if value is not None else None


def _integer(value, minimum, field):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{field} must be an integer >= {minimum}")
    return value


def _label(value, field):
    if not isinstance(value, str) or not value or value.strip() != value:
        raise ValueError(f"{field} must be a nonempty string")
    return value


def _outpoint(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}:(0|[1-9][0-9]{0,9})", value):
        raise ValueError("outpoint must be a display-order lowercase txid:vout")
    txid, index = value.split(":")
    vout = int(index)
    if vout > MAX_U32:
        raise ValueError("outpoint vout exceeds u32")
    return Outpoint(_wire_hash(txid, "outpoint txid"), vout)


def _read_snapshot(path):
    document, digest = _read_document(path, "network", "headers")
    network = _label(document["network"], "snapshot network")
    if not isinstance(document["headers"], list) or not document["headers"]:
        raise ValueError("snapshot headers must be a nonempty array")
    headers, counts = [], {}
    for row in document["headers"]:
        _fields(row, "header", "tx_count")
        header = _hex(row["header"], 80, "header")
        count = _integer(row["tx_count"], 1, "tx_count")
        if count > MAX_U32:
            raise ValueError("tx_count exceeds u32")
        headers.append(header)
        counts[hash256(header)] = count
    return HeaderSnapshot(network, tuple(headers)), counts, digest


def _read_observation(path, point):
    if path is None:
        return None, {}
    document, digest = _read_document(path, "network", "source", "tip", "outpoints")
    network = _label(document["network"], "observation network")
    source = _label(document["source"], "observation source")
    tip = _wire_hash(document["tip"], "observation tip")
    if not isinstance(document["outpoints"], dict):
        raise ValueError("observation outpoints must be an object")
    for encoded, status in document["outpoints"].items():
        _outpoint(encoded)
        if status not in ("spent", "unspent"):
            raise ValueError("outpoint observation must be spent or unspent")
    state = document["outpoints"].get(point.text())
    observation = OutpointObservation(network, tip, point, source, digest, state) if state is not None else None
    return observation, {"source": source, "sha256": digest, "tip": _display(tip)}


def _output_existence(path, outpoint):
    if path is None:
        return {"status": "unknown", "reason": "transaction_missing"}
    try:
        raw = unhexlify(_read_bytes(path).strip())
    except HexError as error:
        raise ValueError("transaction must be even-length raw hex") from error
    transaction = Transaction.parse(raw)
    if transaction.txid_wire() != outpoint.txid:
        return {"status": "unknown", "reason": "transaction_id_mismatch", "txid": transaction.txid()}
    return {"status": "exists" if outpoint.vout < len(transaction.outputs) else "absent",
            "basis": "matching_serialized_transaction", "output_count": len(transaction.outputs)}


def check(policy_path, snapshot_path, proof_path, outpoint, *, observations_path=None, transaction_path=None):
    point = _outpoint(outpoint)
    document, policy_digest = _read_document(
        policy_path, "network", "anchor", "anchor_height", "snapshot_sha256", "min_confirmations", "observation_source")
    snapshot, counts, snapshot_digest = _read_snapshot(snapshot_path)
    network = _label(document["network"], "policy network")
    source = document["observation_source"]
    if source is not None:
        _label(source, "policy observation source")
    minimum = _integer(document["min_confirmations"], 1, "minimum confirmations")
    policy = ChainPolicy(network, _integer(document["anchor_height"], 0, "anchor height"),
                         _wire_hash(document["anchor"], "anchor"), hash256(snapshot.headers[-1]), minimum, source)
    expected_digest = _hex(document["snapshot_sha256"], 32, "snapshot digest").hex()
    snapshot_approved = snapshot_digest == expected_digest
    # The raw snapshot pin covers both the reviewed tip header and its auxiliary counts.
    adopted_input = snapshot if snapshot_approved else HeaderSnapshot(snapshot.network, ())

    proof_document, proof_digest = _read_document(proof_path, "block", "index", "siblings")
    block = _wire_hash(proof_document["block"], "proof block")
    siblings = proof_document["siblings"]
    if not isinstance(siblings, list) or len(siblings) > 32:
        raise ValueError("proof siblings must be an array of at most 32 hashes")
    proof = MerkleProof(block, _integer(proof_document["index"], 0, "proof index"), counts.get(block, 0),
                        tuple(_wire_hash(sibling, "proof sibling") for sibling in siblings))
    observation, observed_metadata = _read_observation(observations_path, point)
    result = replay_chain_evidence(policy, adopted_input, point, proof, observation=observation)
    existence = _output_existence(transaction_path, point)

    headers = {"status": result.headers, "snapshot_sha256": snapshot_digest}
    if result.adopted_tip is not None:
        headers.update(tip=_display(result.adopted_tip), height=result.adopted_tip_height,
                       anchor=_display(policy.checkpoint_hash), anchor_height=policy.checkpoint_height)
    elif not snapshot_approved:
        headers["reason"] = "snapshot_digest_mismatch"

    spend = {"status": result.observed_status, "scope": result.observation_scope, **observed_metadata}
    if observation is None and observed_metadata:
        spend["scope"] = "outpoint_missing"
    if existence["status"] == "absent":
        spend.update(status="unknown", scope="output_absent")
    return {
        "schema_version": 1,
        "network": network,
        "outpoint": point.text(),
        "policy_sha256": policy_digest,
        "headers": headers,
        "inclusion": {"status": result.inclusion, "height": result.included_height,
                      "block": _display(result.proof_block), "proof_sha256": proof_digest, "txid": _display(point.txid)},
        "confirmations": {"status": result.confirmation, "required": minimum, "count": result.confirmations},
        "outpoint_existence": existence,
        "spend": spend,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(prog="4thgraph cpn verify-chain-evidence", description=__doc__)
    parser.add_argument("--policy", required=True, help="reviewer-approved snapshot and confirmation policy")
    parser.add_argument("--snapshot", required=True, help="linked headers and transaction counts pinned by the policy")
    parser.add_argument("--proof", required=True, help="payment transaction's complete Merkle branch")
    parser.add_argument("--outpoint", required=True, help="reviewer-selected payment txid:vout")
    parser.add_argument("--transaction", help="original transaction in hex for independent output existence")
    parser.add_argument("--observations", help="independently acquired outpoint observations")
    args = parser.parse_args(argv)
    try:
        report = check(args.policy, args.snapshot, args.proof, args.outpoint,
                       observations_path=args.observations, transaction_path=args.transaction)
    except (OSError, RecursionError, ValueError) as error:
        print_json({"status": "input_error", "reason": str(error)})
        return 2
    print_json(report)
    threshold = report["confirmations"]["status"] == "threshold_met"
    exists = args.transaction is None or report["outpoint_existence"]["status"] == "exists"
    return 0 if threshold and exists else 1
