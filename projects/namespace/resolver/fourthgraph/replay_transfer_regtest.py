#!/usr/bin/env python3
"""Exercise YNS P2PK transfer replay on an isolated Apple Container regtest node."""

import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from yns_bsv_transfer import build_transfer, replay_transfers  # noqa: E402
from yns_fourthgraph import FOURTHGRAPH_REVISION, _backend, assemble, build  # noqa: E402
from yns_gossip import GossipIndex  # noqa: E402
from yns_outpoint_observation import observe_current  # noqa: E402


NODE_IMAGE = (
    "docker.io/bitcoinsv/bitcoin-sv@sha256:"
    "d96fe4786a00e5fc10bc9e0e76a6006376f9472d4eb74d07e4c1e0d019493d33"
)
SECP256K1_ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _run(*args):
    return subprocess.run(args, text=True, stdin=subprocess.DEVNULL, capture_output=True,
                          check=True, timeout=90).stdout.strip()


def _require(condition, message):
    if not condition:
        raise ValueError(message)


@contextmanager
def _node(data_dir, *, on_name=None):
    name = f"yns-transfer-regtest-{uuid4().hex[:12]}"
    if on_name is not None:
        on_name(name)

    def rpc(method, *args):
        return _run(
            "container", "exec", name, "bitcoin-cli", "-regtest", "-datadir=/data",
            method, *(str(arg) for arg in args),
        )

    started = False
    try:
        _run(
            "container", "run", "--platform", "linux/amd64", "--cpus", "2", "--memory", "1G",
            "--detach", "--rm", "--name", name, "--network", "none",
            "--volume", f"{data_dir}:/data", "--entrypoint", "/usr/local/bin/bitcoind",
            NODE_IMAGE, "-regtest", "-server", "-datadir=/data", "-rpcbind=127.0.0.1",
            "-disablewallet", "-txindex=1", "-persistmempool=0", "-dbcache=64",
            "-listen=0", "-connect=0", "-dnsseed=0", "-discover=0", "-minminingtxfee=0.000005",
            "-genesisactivationheight=1", "-chronicleactivationheight=2",
            "-excessiveblocksize=1000000000", "-maxstackmemoryusageconsensus=100000000",
            "-printtoconsole",
        )
        started = True
        deadline = time.monotonic() + 60
        while True:
            try:
                info = json.loads(rpc("getblockchaininfo"))
                break
            except subprocess.CalledProcessError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.25)
        _require(info["chain"] == "regtest", "expected a regtest node")
        yield rpc, _run("container", "exec", name, "bitcoind", "--version").splitlines()[0]
    finally:
        try:
            _run("container", "stop", name)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
            if started:
                raise


def _public_key(key):
    return key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint,
    )


def _regtest_address(owner_hash, hash256):
    payload = b"\x6f" + owner_hash
    encoded = ""
    value = int.from_bytes(payload + hash256(payload)[:4], "big")
    while value:
        value, digit = divmod(value, len(BASE58))
        encoded = BASE58[digit] + encoded
    return encoded


def _sign(intent, candidate, keys, checkout, push, *, publish_public_key=False):
    unlocks = []
    for request, key in zip(candidate["signing_requests"], keys, strict=True):
        digest = bytes.fromhex(request["digest_hex"])
        signature = key.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
        r, s = utils.decode_dss_signature(signature)
        der = utils.encode_dss_signature(r, min(s, SECP256K1_ORDER - s))
        unlock = push(der + bytes([request["sighash"]]))
        if publish_public_key:
            unlock += push(_public_key(key))
        unlocks.append(unlock.hex())
    return assemble(intent, unlocks, checkout)


def _mine(rpc, address, count=1):
    hashes_mined = json.loads(rpc("generatetoaddress", count, address))
    _require(len(hashes_mined) == count, "node produced the wrong number of blocks")
    selected = rpc("getbestblockhash")
    _require(hashes_mined[-1] == selected, "generated block differs from the node-selected tip")
    return selected


def _broadcast(rpc, signed):
    txid = rpc("sendrawtransaction", signed["transaction_hex"])
    _require(txid == signed["txid"], "node transaction ID differs from 4thGraph")
    return txid


def _block(rpc, block_hash, tx_api):
    metadata = json.loads(rpc("getblock", block_hash, 1))
    count = metadata["num_tx"]
    _require(metadata["hash"] == block_hash and metadata["confirmations"] > 0,
             "node metadata does not describe the selected active block")
    header = rpc("getblockheader", block_hash, "false")
    txs = [rpc("getrawtransaction", txid, "false") for txid in metadata["tx"]]
    raw = rpc("getblock", block_hash, 0)
    _require(raw == header + tx_api.compact(count).hex() + "".join(txs), "raw block differs from RPC transaction vector")
    return metadata, {"header_hex": header, "transactions": txs}


def _register_header(index, rpc, target):
    header = json.loads(rpc("getblockheader", target, "true"))
    _require(header["hash"] == target and header["confirmations"] > 0,
             "expected a selected active header")
    index.register_branch([rpc("getblockheader", target, "false")], {target: header["num_tx"]}, target=target)


def _ingest_point(index, rpc, block_hash, txid):
    proof = json.loads(rpc("getmerkleproof2", block_hash, txid, "true"))
    _require(proof["target"] == block_hash, "node returned proof for an unexpected block")
    result = index.ingest({
        "transaction_hex": proof["txOrId"], "block_hash": block_hash,
        "position": proof["index"], "siblings": [node for node in proof["nodes"] if node != "*"],
    })
    _require(result["txid"] == txid, "node returned proof for an unexpected transaction")


def _observe_node(index, rpc, target):
    def get_rpc(request):
        txid, vout, include_mempool = request["params"]
        # Keep the exact numeric JSON value written by the node.
        result = rpc(request["method"], txid, vout, json.dumps(include_mempool)) or "null"
        fields = json.dumps({"id": request["id"], "error": None})
        return fields[:-1] + ',"result":' + result + '}'

    return observe_current(index, target, get_rpc=get_rpc)


def _run_fixture(checkout, data_dir):
    tx_api, payments, script = _backend(checkout, ("transaction", "native_payments", "script"))
    # These scalars are public test fixtures used only by the isolated regtest.
    mining_key, old_key, new_key = (ec.derive_private_key(i, ec.SECP256K1()) for i in (1, 2, 3))
    mining_pub, old_pub, new_pub = (_public_key(key) for key in (mining_key, old_key, new_key))
    mining_hash = hashlib.new("ripemd160", hashlib.sha256(mining_pub).digest()).digest()
    mining_lock = payments.p2pkh_lock(mining_hash).hex()
    mining_address = _regtest_address(mining_hash, tx_api.hash256)
    funding_lock = payments.p2pk_lock(mining_pub).hex()
    carrier_value = 25_000

    with _node(data_dir) as (rpc, version):
        _require(rpc("getblockcount") == "0", "fresh node must start at genesis")
        _mine(rpc, mining_address, 101)
        first_block = json.loads(rpc("getblock", rpc("getblockhash", 1), 1))
        coinbase = rpc("getrawtransaction", first_block["tx"][0], "false")
        coinbase_out = tx_api.Transaction.parse(bytes.fromhex(coinbase)).outputs[0]
        _require(coinbase_out.script.hex() == mining_lock, "mined coinbase pays the wrong fixture key")

        funding_intent = {
            "inputs": [{"previous_transaction_hex": coinbase, "vout": 0}],
            "outputs": [
                {"satoshis": carrier_value, "script_hex": payments.p2pk_lock(old_pub).hex()},
                {"satoshis": 10_000, "script_hex": funding_lock},
            ],
            "change": {"fee_satoshis": 1_000, "script_hex": mining_lock},
        }
        funding = _sign(
            funding_intent, build(funding_intent, checkout), [mining_key], checkout, script.push,
            publish_public_key=True,
        )
        funding_txid = _broadcast(rpc, funding)
        checkpoint_hash = _mine(rpc, mining_address)
        checkpoint_metadata, checkpoint_block = _block(rpc, checkpoint_hash, tx_api)
        _require(funding["transaction_hex"] in checkpoint_block["transactions"], "checkpoint omitted funding")
        checkpoint = {"block_hash": checkpoint_hash, "height": checkpoint_metadata["height"]}

        # The caller supplies an established lease as the starting trust assumption.
        lease = {
            "namespace": hashlib.sha256(b"yns isolated regtest namespace").hexdigest(),
            "name": "pay",
            "generation": 1,
            "expiry_height": checkpoint["height"] + 20,
            "zone_root": hashlib.sha256(b"yns isolated regtest zone").hexdigest(),
            "owner": old_pub.hex(),
            "outpoint": {"txid": funding_txid, "vout": 0},
            "satoshis": carrier_value,
        }
        before = replay_transfers(
            lease, [], checkout, checkpoint=checkpoint, target=checkpoint_hash, transaction_counts={},
        )
        _require(before["status"] == "current" and before["lease"] == lease and not before["events"],
                 "checkpoint replay does not preserve the starting lease")
        gossip = GossipIndex(lease, checkpoint, checkout)
        start_observation = _observe_node(gossip, rpc, checkpoint_hash)
        _require(start_observation["status"] == "current" and start_observation["lease"] == lease,
                 "node did not observe the original lease at the checkpoint")

        transfer = build_transfer(
            lease, funding["transaction_hex"], new_pub.hex(), checkout,
            funding=[{"previous_transaction_hex": funding["transaction_hex"], "vout": 1}],
            fee_satoshis=1_000, change_script_hex=funding_lock,
        )
        signed = _sign(
            transfer["intent"], transfer["candidate"], [old_key, mining_key], checkout, script.push,
        )
        transfer_txid = _broadcast(rpc, signed)
        transfer_hash = _mine(rpc, mining_address)
        transfer_metadata, transfer_block = _block(rpc, transfer_hash, tx_api)
        _require(signed["transaction_hex"] in transfer_block["transactions"], "selected block omitted transfer")
        after = replay_transfers(
            lease, [transfer_block], checkout, checkpoint=checkpoint, target=transfer_hash,
            transaction_counts={transfer_hash: transfer_metadata["num_tx"]},
        )
        expected_outpoint = {"txid": transfer_txid, "vout": 0}
        expected = {**lease, "owner": new_pub.hex(), "outpoint": expected_outpoint}
        _require(after["status"] == "current" and after["lease"] == expected, "replay did not install the new owner")
        _require(
            len(after["events"]) == 1 and after["events"][0]["status"] == "transferred"
            and after["events"][0]["previous_outpoint"] == lease["outpoint"],
            "replay did not bind the transfer to the starting outpoint",
        )
        _require(rpc("gettxout", funding_txid, 0, "false") in ("", "null"), "old carrier is still unspent")
        live = json.loads(rpc("gettxout", transfer_txid, 0, "false") or "null")
        _require(live is not None
                 and live["scriptPubKey"]["hex"] == transfer["intent"]["outputs"][0]["script_hex"],
                 "the node has no unspent carrier under the new owner's lock")
        _register_header(gossip, rpc, transfer_hash)
        before_gossip = _observe_node(gossip, rpc, transfer_hash)
        _require(before_gossip["status"] == "evidence_unavailable" and before_gossip["lease"] is None
                 and before_gossip["reason"] == "outpoint_not_observed",
                 "missing gossip allowed the old carrier to be returned as current")
        _ingest_point(gossip, rpc, transfer_hash, transfer_txid)
        after_gossip = _observe_node(gossip, rpc, transfer_hash)
        _require(after_gossip["status"] == "current" and after_gossip["lease"] == expected,
                 "point proof and node observation did not identify the replacement lease")
        try:
            replay_transfers(
                lease, [], checkout, checkpoint=checkpoint, target=transfer_hash, transaction_counts={},
            )
        except ValueError as error:
            _require("empty range" in str(error), "stale replay failed for an unexpected reason")
        else:
            raise ValueError("the checkpoint alone was accepted as the later transfer block")

        rpc("invalidateblock", transfer_hash)
        _require(rpc("getbestblockhash") == checkpoint_hash, "node did not return to the checkpoint")

    # The restarted node shares only this fixture's private data directory.
    # With persistence disabled the invalidated transfer does not re-enter the next branch.
    with _node(data_dir) as (rpc, restarted_version):
        _require(restarted_version == version, "node version changed across restart")
        _require(rpc("getbestblockhash") == checkpoint_hash and json.loads(rpc("getrawmempool")) == [],
                 "alternate branch must start at the checkpoint with an empty mempool")
        spend_intent = {
            **transfer["intent"],
            "outputs": [transfer["intent"]["outputs"][0]],
        }
        spend = _sign(
            spend_intent, build(spend_intent, checkout), [old_key, mining_key], checkout, script.push,
        )
        spend_txid = _broadcast(rpc, spend)
        alternate_hash = _mine(rpc, mining_address)
        alternate_metadata, alternate_block = _block(rpc, alternate_hash, tx_api)
        _require(alternate_metadata["height"] == transfer_metadata["height"]
                 and alternate_hash != transfer_hash, "expected competing blocks at the same height")
        _require(spend["transaction_hex"] in alternate_block["transactions"], "alternate block omitted spend")
        alternate = replay_transfers(
            lease, [alternate_block], checkout, checkpoint=checkpoint, target=alternate_hash,
            transaction_counts={alternate_hash: alternate_metadata["num_tx"]},
        )
        _require(
            alternate["status"] == "spent_without_successor" and alternate["lease"] is None
            and len(alternate["events"]) == 1 and alternate["events"][0]["spending_txid"] == spend_txid
            and alternate["events"][0]["reason"] == "transfer_marker_mismatch",
            "ordinary BSV spend must end the YNS lease on the alternate branch",
        )
        stale_gossip = _observe_node(gossip, rpc, transfer_hash)
        _require(stale_gossip["status"] == "evidence_unavailable" and stale_gossip["lease"] is None,
                 "node observation promoted a carrier from the orphaned branch")
        _register_header(gossip, rpc, alternate_hash)
        _ingest_point(gossip, rpc, alternate_hash, spend_txid)
        alternate_gossip = _observe_node(gossip, rpc, alternate_hash)
        _require(alternate_gossip["status"] == "evidence_unavailable"
                 and alternate_gossip["reason"] == "no_qualified_successor",
                 "unqualified spend promoted a YNS lease on the alternate branch")
        try:
            replay_transfers(
                lease, [transfer_block], checkout, checkpoint=checkpoint, target=alternate_hash,
                transaction_counts={alternate_hash: alternate_metadata["num_tx"]},
            )
        except ValueError as error:
            _require("independently selected target" in str(error), "previous branch failed for an unexpected reason")
        else:
            raise ValueError("the previous branch's transfer was accepted for the alternate block")

    return {
        "status": "pass",
        "scope": "isolated BSV regtest transfer replay from an established lease",
        "node": version,
        "image": NODE_IMAGE,
        "fourthgraph_revision": FOURTHGRAPH_REVISION,
        "funding_txid": funding_txid,
        "checkpoint": checkpoint,
        "checkpoint_owner": before["lease"]["owner"],
        "transfer": {
            "block_hash": transfer_hash, "height": transfer_metadata["height"],
            "transaction_count": transfer_metadata["num_tx"], "txid": transfer_txid,
            "wire_bytes": len(bytes.fromhex(signed["transaction_hex"])),
            "owner": after["lease"]["owner"], "status": after["status"],
        },
        "stale_checkpoint_rejected": True,
        "same_height_previous_branch_rejected": True,
        "outpoint_observation": {
            "checkpoint": start_observation["status"],
            "without_transfer_event": before_gossip["status"],
            "recovered": after_gossip["status"],
            "currentness": after_gossip["currentness"],
            "orphaned_branch": stale_gossip["status"],
            "unqualified_successor": alternate_gossip["reason"],
        },
        "alternate": {
            "block_hash": alternate_hash, "height": alternate_metadata["height"],
            "transaction_count": alternate_metadata["num_tx"], "txid": spend_txid,
            "status": alternate["status"], "reason": alternate["events"][0]["reason"],
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fourthgraph", required=True, type=Path, help="clean, pinned 4thGraph checkout")
    args = parser.parse_args()
    try:
        with TemporaryDirectory(prefix="yns-transfer-regtest-") as data_dir:
            result = _run_fixture(args.fourthgraph, Path(data_dir).resolve())
    except subprocess.CalledProcessError as error:
        parser.exit(2, f"command failed: {error.stderr}\n")
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        parser.exit(2, f"regtest failed: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
