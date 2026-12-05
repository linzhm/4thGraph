"""Explicit read-only BSV testnet evidence for the application launcher."""

from dataclasses import asdict
import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, build_opener

from fourthgraph.bsv.transaction import Outpoint, Transaction, hash256
from fourthgraph.replay.chain_evidence import (
    ChainPolicy, HeaderSnapshot, MerkleProof, replay_chain_evidence,
)

NETWORK = "bsv-testnet"
TESTNET_SOURCE = "https://api.whatsonchain.com/v1/bsv/test"
TOOLCHAIN = "2c831ea869b9910e8e638273d45167a072554b15"


def hash_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("expected a lowercase display-order hash")
    return bytes.fromhex(value)[::-1]


def uint32(value):
    if type(value) is not int or not 0 <= value < 2**32:
        raise ValueError("expected a header uint32")
    return value.to_bytes(4, "little")


def header_bytes(record):
    previous = record["previousblockhash"] or "0" * 64
    raw = (uint32(record["version"] & 0xFFFFFFFF) + hash_id(previous) + hash_id(record["merkleroot"])
           + uint32(record["time"]) + uint32(int(record["bits"], 16)) + uint32(record["nonce"]))
    if hash256(raw) != hash_id(record["hash"]):
        raise ValueError("header hash mismatch")
    return raw


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        return None


def fetch(source, path):
    with build_opener(NoRedirect()).open(source + path, timeout=10) as response:
        raw = response.read(256_001)
    if len(raw) > 256_000:
        raise ValueError("preflight response exceeds size limit")
    return raw


def tsc_proof(txid, block, leaf_count, record):
    if hash_id(record["txOrId"]) != txid or hash_id(record["target"]) != block:
        raise ValueError("proof reference mismatch")
    index, node, siblings = record["index"], txid, []
    if (type(leaf_count) is not int or type(index) is not int or not 0 <= index < leaf_count
            or len(record["nodes"]) != (leaf_count - 1).bit_length()):
        raise ValueError("proof tree shape mismatch")
    offset, width = index, leaf_count
    for item in record["nodes"]:
        if (item == "*") != ((offset ^ 1) >= width):
            raise ValueError("proof duplicate marker mismatch")
        sibling = node if item == "*" else hash_id(item)
        siblings.append(sibling)
        node = hash256(sibling + node if offset & 1 else node + sibling)
        width, offset = (width + 1) // 2, offset // 2
    return MerkleProof(block, index, leaf_count, tuple(siblings))


def replay(profile, tip, headers, outpoint, proof, observation=None, *, network=NETWORK):
    """Adapt reviewer-controlled header snapshots and observations to #216."""
    checkpoint = profile["checkpoint"]
    policy = ChainPolicy(profile["network"], checkpoint["height"], hash_id(checkpoint["hash"]), tip,
                         profile["min_confirmations"], profile["observation_source"])
    return replay_chain_evidence(policy, HeaderSnapshot(network, headers), outpoint, proof,
                                 observation=observation)


def preflight(profile, get=fetch):
    """Check the known payment against its pinned block and sample the provider tip."""
    if profile["network"] != NETWORK or any(profile[field] != TESTNET_SOURCE for field in (
            "header_source", "transaction_source")):
        raise ValueError("explicit BSV testnet sources are required")
    headers, payments = profile["header_source"], profile["transaction_source"]
    source_data = {}

    def read(source, path, *, decoded=True):
        raw = get(source, path)
        if decoded:
            value = json.loads(raw)
        else:
            value = raw.decode("ascii").strip()
        source_data[path] = value
        return value

    result = {"schema": "4thgraph.spv-token.testnet-preflight/1", "network": NETWORK,
              "header_source": headers, "transaction_source": payments, "token_acceptance": "not_run",
              "chain_toolchain_revision": TOOLCHAIN, "inputs": source_data}
    try:
        info = read(headers, "/chain/info")
        if info["chain"] != "test":
            raise ValueError("provider network mismatch")
        genesis = read(headers, "/block/0/header")
        if (genesis["height"] != 0 or genesis["hash"] != profile["genesis"]
                or hash256(header_bytes(genesis)) != hash_id(profile["genesis"])):
            raise ValueError("testnet genesis mismatch")
        tip_hash = info["bestblockhash"]
        tip = read(headers, f"/block/{hash_id(tip_hash)[::-1].hex()}/header")
        if tip["hash"] != tip_hash or tip["height"] != info["blocks"]:
            raise ValueError("tip header mismatch")
        tip_header = header_bytes(tip)
        checkpoint = profile["checkpoint"]
        block = read(headers, f"/block/{hash_id(checkpoint['hash'])[::-1].hex()}/header")
        if block["hash"] != checkpoint["hash"] or block["height"] != checkpoint["height"]:
            raise ValueError("checkpoint mismatch")
        txid = profile["known_payment"]["txid"]
        vout = profile["known_payment"]["vout"]
        txid_wire = hash_id(txid)
        tx = Transaction.parse(bytes.fromhex(read(payments, f"/tx/{txid}/hex", decoded=False)))
        if tx.txid_wire() != txid_wire or type(vout) is not int or not 0 <= vout < len(tx.outputs):
            raise ValueError("known payment outpoint mismatch")
        info_tx = read(payments, f"/tx/hash/{txid}")
        if (info_tx["txid"], info_tx["blockhash"], info_tx["blockheight"]) != (
                txid, block["hash"], block["height"]):
            raise ValueError("provider transaction block mismatch")
        proofs = read(payments, f"/tx/{txid}/proof/tsc")
        proof_record, = [item for item in proofs if item["target"] == block["hash"]]
        block_wire = hash_id(block["hash"])
        proof = tsc_proof(txid_wire, block_wire, block["num_tx"], proof_record)
        outpoint = Outpoint(txid_wire, vout)
        verdict = replay(profile, block_wire, (header_bytes(block),), outpoint, proof)
        if verdict.inclusion != "included":
            raise ValueError("Merkle inclusion does not match pinned checkpoint")
    except (TimeoutError, URLError, OSError) as error:
        reason = error.reason if isinstance(error, URLError) else error
        if isinstance(reason, TimeoutError):
            diagnostic = "timeout"
        elif isinstance(error, HTTPError):
            diagnostic = f"http_{error.code}"
        else:
            diagnostic = "source_unavailable"
        return {**result, "status": "unavailable", "diagnostic": diagnostic}
    except (KeyError, TypeError, ValueError) as error:
        return {**result, "status": "rejected", "diagnostic": str(error)}

    chain = asdict(verdict)
    chain["outpoint"] = outpoint.text()
    for field in ("adopted_tip", "proof_block"):
        chain[field] = chain[field][::-1].hex()
    return {
        **result, "status": "passed",
        "sampled_provider_tip": {"hash": tip_hash, "height": tip["height"], "header": tip_header.hex()},
        "known_payment": {"outpoint": outpoint.text(), "satoshis": tx.outputs[vout].value,
                          "checkpoint_inclusion": chain, "depth_at_sampled_tip": "unchecked"},
        "scope": "checkpoint Merkle inclusion and separate provider tip sampling",
    }
