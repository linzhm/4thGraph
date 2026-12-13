#!/usr/bin/env python3
"""Confirm the fixed-slot Root to Lease path on an isolated BSV regtest node."""

import argparse
from dataclasses import replace
from hashlib import new, sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

YNS_ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(YNS_ROOT / "python"), str(YNS_ROOT / "fourthgraph")]
from replay_transfer_regtest import NODE_IMAGE, _broadcast, _mine, _node, _regtest_address, _require
from yns_namespace import FOURTHGRAPH_REVISION, approved_operation, load_namespace
from yns_beef import export_beef_v1, verify_beef_v1
from yns_gossip import ConfirmedEvents

# Public deterministic regtest keys. These must never receive real funds.
SECP256K1_ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141


def _key(scalar):
    private = ec.derive_private_key(scalar, ec.SECP256K1())
    public = private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint)
    return private, public, new("ripemd160", sha256(public).digest()).digest()


def _fixture_signature(private, digest):
    encoded = private.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256()), deterministic_signing=True))
    r, scalar = utils.decode_dss_signature(encoded)
    return utils.encode_dss_signature(r, min(scalar, SECP256K1_ORDER - scalar)) + b"\x41"


def _funding_signer(key, push, *, pubkey=False):
    def sign(parent, candidate, index, digest):
        witness = push(_fixture_signature(key[0], digest))
        return witness + (push(key[1]) if pubkey else b"")
    return sign


def _approved_namespace():
    names = ("YNS_NAMESPACE_PAIR_MANIFEST", "YNS_NAMESPACE_PAIR_SHA256",
             "YNS_NAMESPACE_LEASE_MANIFEST", "YNS_NAMESPACE_LEASE_SHA256")
    values = [os.environ.get(name) for name in names]
    if any(not value for value in values):
        raise ValueError("set separately approved pair and Lease manifest paths and SHA-256 digests")
    return Path(values[0]).resolve(strict=True), values[1], Path(values[2]).resolve(strict=True), values[3]


def broadcast(rpc, transaction):
    return _broadcast(rpc, {"txid": transaction.txid(), "transaction_hex": transaction.serialize().hex()})


def reject_script(rpc, transaction):
    try:
        broadcast(rpc, transaction)
    except subprocess.CalledProcessError as error:
        reason = error.stderr.strip()
        _require("error code: -26" in reason and "script-verify-flag-failed" in reason,
                 f"node rejected the transaction for a reason other than Script: {reason}")
        return reason
    raise ValueError("node accepted a prohibited spend")


def _negative_settlement(pair, candidate, parent):
    """Make fresh policy witnesses for a deliberately invalid successor.

    The public ABI correctly refuses these candidates before witness creation;
    this fixture bypasses that host precheck to test the actual node Script.
    """
    result = candidate
    for index in (0, 1):
        item = candidate.inputs[index]
        _require(item.txid == parent.txid_wire() and item.vout < len(parent.outputs), "wrong negative parent")
        image = pair.tx.preimage_forkid(candidate, index, parent.outputs[item.vout].value, pair.code, 0x41)
        witness = b"".join(pair.script.push(value) for value in (b"", pair.lease_code, image))
        result = result.with_script(index, witness)
    return result


def _negative_renewal(lease, candidate, previous, funding, owner, sponsor, state, change):
    """Sign an invalid renewal for an independent node-Script rejection test."""
    tx, push = lease.tx, lease.script.push
    _require(candidate.inputs[0].txid == previous.txid_wire() and
             candidate.inputs[1].txid == funding.txid_wire(), "wrong negative renewal parents")
    funding_output = funding.outputs[candidate.inputs[1].vout]
    image0 = tx.preimage_forkid(candidate, 0, previous.outputs[0].value, lease.code, 0x41)
    image1 = tx.preimage_forkid(candidate, 1, funding_output.value, funding_output.script, 0x41)
    intent = b"\x02" + state.encode()[32:]
    change_data = change[0].to_bytes(8, "little") + change[1]
    fields = (candidate.inputs[1].outpoint(), intent, change_data,
              _fixture_signature(owner[0], tx.hash256(image0)), owner[1], image0)
    return candidate.with_script(0, b"".join(push(item) for item in fields)).with_script(
        1, push(_fixture_signature(sponsor[0], tx.hash256(image1))))


def _header(rpc, block_hash):
    metadata = json.loads(rpc("getblockheader", block_hash, "true"))
    _require(metadata["hash"] == block_hash and metadata["confirmations"] > 0,
             "expected a header on the active regtest branch")
    _require(type(metadata["num_tx"]) is int and metadata["num_tx"] > 0,
             "expected a transaction count from the validating regtest node")
    return metadata


def _source_bundle(rpc, checkout, accepted, point_events, *, end_key="settle"):
    # The fixture already knows the required stage transactions. A client
    # uses separately acquired YNS lineage rules to decide what it requires.
    start, end = accepted["root"], accepted[end_key]
    target = end["block_hash"]
    _require(rpc("getbestblockhash") == target, "expected settlement at the selected regtest tip")
    anchor_height = start["height"] - 1
    checkpoint = {"block_hash": rpc("getblockhash", anchor_height), "height": anchor_height}
    headers, counts = [], {}
    for height in range(anchor_height + 1, end["height"] + 1):
        block_hash = rpc("getblockhash", height)
        metadata = _header(rpc, block_hash)
        _require(metadata["height"] == height, "header reported a different regtest height")
        headers.append(rpc("getblockheader", block_hash, "false"))
        counts[block_hash] = metadata["num_tx"]

    producer, verifier = (ConfirmedEvents(checkpoint, checkout) for _ in range(2))
    for feed in (producer, verifier):
        feed.register_branch(headers, counts, target=target)
    required_txids = [stage["txid"] for stage in accepted.values()]
    events = [point_events[txid] for txid in required_txids]
    for txid, event in zip(required_txids, events, strict=True):
        _require(producer.ingest(event)["txid"] == txid, "point proof did not identify its fixture stage")
    full = export_beef_v1(producer, target=target, txids=required_txids)
    _require(verify_beef_v1(full, verifier, target=target, expected_txids=required_txids) == events,
             "client recovered different raw transactions or inclusion proofs")
    terminal_txid = end["txid"]
    terminal = export_beef_v1(producer, target=target, txids=[terminal_txid])
    _require(verify_beef_v1(terminal, verifier, target=target, expected_txids=[terminal_txid]) == events[-1:],
             "terminal-only proof did not verify the actual terminal inclusion")
    try:
        verify_beef_v1(terminal, verifier, target=target, expected_txids=required_txids)
    except ValueError as error:
        _require("independently expected set" in str(error), "terminal-only proof failed for the wrong reason")
    else:
        raise ValueError("terminal-only BEEF supplied the required fixture source set")
    _require(not verifier.inventory(), "BEEF verification modified the client inventory")

    def describe(payload):
        return {"bytes": len(payload), "sha256": sha256(payload).hexdigest(), "hex": payload.hex()}

    return {
        "scope": "BEEF V1 inclusion at node-selected regtest headers with independently known fixture txids",
        "checkpoint": checkpoint, "target": target, "headers": headers, "transaction_counts": counts,
        "required_txids": required_txids,
        "full": describe(full), "terminal_only": describe(terminal),
        "terminal_only_source_set_rejected": True,
    }


@approved_operation
def run(checkout, data_dir):
    # Every key is public test material used only inside this regtest.
    miner, miner_public, miner_hash = _key(1)
    _, _, payout = _key(17)
    bidders = (_key(19), _key(20), _key(21))
    buyer, sponsor = _key(22), _key(23)
    prices = (100_001, 110_002, 121_003)
    funding_fee = 10_000
    (data_dir / "bitcoin.conf").write_text("checknonfinalfreq=200\n", encoding="utf-8")

    namespace = load_namespace(checkout)
    approvals = _approved_namespace()
    LeaseState = namespace.LeaseState
    lease = namespace.compile_lease(renewal_recipient=payout)
    with _node(data_dir) as (rpc, version):
        _require(rpc("getblockcount") == "0", "node must start at genesis")
        genesis = rpc("getblockhash", 0)
        program = namespace.compile_root(chain_id=bytes.fromhex(genesis), payout_hash=payout,
                                         lease_code=lease.code, credential_amount=22_000)
        pair = program.pair
        contracts = namespace.NamespaceContracts(*approvals, program=program, lease=lease)
        tx, payments, script = pair.tx, pair.payments, pair.script
        address = _regtest_address(miner_hash, tx.hash256)
        _mine(rpc, address, 101)
        point_events = {}

        def confirmed(block, transaction, *, coinbase_only=False):
            metadata = _header(rpc, block)
            raw = transaction.serialize().hex()
            txid = transaction.txid()
            if coinbase_only:
                _require(metadata["num_tx"] == 1 and metadata["merkleroot"] == txid,
                         "the first regtest header did not commit the fixture coinbase")
            else:
                try:
                    proof = json.loads(rpc("getmerkleproof2", block, txid, "true"))
                except subprocess.CalledProcessError as error:
                    raise ValueError(f"point proof failed for {txid} at {metadata['height']}: {error.stderr}") from error
                _require(proof["target"] == block and proof["txOrId"] == raw,
                         f"point proof changed the block or transaction for {txid}")
                point_events[txid] = {
                    "transaction_hex": raw, "block_hash": block, "position": proof["index"],
                    "siblings": [node for node in proof["nodes"] if node != "*"],
                }
            return {
                "txid": txid, "height": metadata["height"], "block_hash": block,
                "transaction_hex": raw, "wire_bytes": len(raw) // 2,
                "witness_bytes": [len(item.script) for item in transaction.inputs],
            }

        def publish(transaction):
            broadcast(rpc, transaction)
            return confirmed(_mine(rpc, address), transaction)

        first_block = rpc("getblockhash", 1)
        first_header = _header(rpc, first_block)
        _require(first_header["num_tx"] == 1, "the first regtest block must contain only a coinbase")
        coinbase_raw = rpc("getrawtransaction", first_header["merkleroot"], "false")
        coinbase = tx.Transaction.parse(bytes.fromhex(coinbase_raw))
        wallet_locks = tuple(payments.p2pk_lock(key[1]) for key in bidders)
        funding_outputs = (tx.Output(program.root_amount, program.root_lock),) + tuple(
            tx.Output(price + funding_fee, lock) for price, lock in zip(prices, wallet_locks, strict=True)
        )
        lease_funding = tx.Output(20_000, payments.p2pk_lock(sponsor[1]))
        funding_outputs += (lease_funding,) * 4
        change = coinbase.outputs[0].value - sum(out.value for out in funding_outputs) - funding_fee
        _require(change > 0, "coinbase cannot fund the root and fee")
        funding_outputs += (tx.Output(change, payments.p2pkh_lock(miner_hash)),)
        funding_candidate = tx.Transaction((tx.Input(coinbase.txid_wire(), 0),), funding_outputs)
        digest = tx.hash256(tx.preimage_forkid(funding_candidate, 0, coinbase.outputs[0].value,
                                              coinbase.outputs[0].script, 0x41))
        miner_key = (miner, miner_public, miner_hash)
        root = funding_candidate.with_script(0, _funding_signer(miner_key, script.push, pubkey=True)(
            coinbase, funding_candidate, 0, digest))
        funding = {"coinbase": confirmed(first_block, coinbase, coinbase_only=True)}
        accepted = {"root": publish(root)}

        allocation = program.allocate(root)
        wrong = replace(allocation, outputs=(tx.Output(pair.credential_amount, wallet_locks[0]),))
        rejected = {"wrong_free_output": reject_script(rpc, program.allocation_witness(wrong, root))}
        free = program.allocation_witness(allocation, root)
        accepted["allocation"] = publish(free)

        _, _, opening_leader = bidders[0]
        opening_signer = _funding_signer(bidders[0], script.push)
        cursor = program.first_state(free, opening_leader, sha256(b"rooted opening zone").digest(), prices[0])
        unsigned = program.opening(free, root, cursor, funding_vout=1)
        wrong_state = replace(cursor, round_id=sha256(b"different Free outpoint").digest())
        wrong = replace(unsigned, outputs=pair.pair_outputs(wrong_state))
        rejected["substitute_round"] = reject_script(
            rpc, program.opening_witness(wrong, free, root, opening_signer, wrong_state),
        )
        rejected["swap_opening_roles"] = reject_script(
            rpc, program.opening_witness(replace(unsigned, outputs=unsigned.outputs[::-1]),
                                         free, root, opening_signer, cursor),
        )
        previous = program.opening_witness(unsigned, free, root, opening_signer, cursor)
        accepted["open"] = publish(previous)

        for index, label in enumerate(("bid_one", "bid_two"), start=1):
            _, _, leader = bidders[index]
            state = replace(cursor, leader=leader, zone=sha256(label.encode()).digest(), price=prices[index])
            unsigned = pair.bid(previous, root, cursor, state, funding_vout=index + 1)
            bid = contracts.pair_spend(previous, unsigned, "bid", funding_parent=root,
                                       funding_signer=_funding_signer(bidders[index], script.push))
            accepted[label] = publish(bid)
            _require(bid.outputs[2] == tx.Output(cursor.price, payments.p2pkh_lock(cursor.leader)),
                     f"{label} did not refund the actual prior leader")
            previous, cursor = bid, state

        unsigned = pair.settlement(previous, cursor)
        wrong_lease = lease.output(LeaseState(cursor.round_id, opening_leader, cursor.zone, pair.expiry_height))
        different_code = replace(unsigned.outputs[0], script=unsigned.outputs[0].script + b"\x61")
        forged = replace(unsigned, outputs=(different_code, unsigned.outputs[1]))
        rejected["substitute_lease_code"] = reject_script(rpc, _negative_settlement(pair, forged, previous))
        wrong = replace(unsigned, outputs=(wrong_lease,) + unsigned.outputs[1:])
        rejected["substitute_winner"] = reject_script(rpc, _negative_settlement(pair, wrong, previous))
        settled = contracts.pair_spend(previous, unsigned, "settle")
        settled_id = broadcast(rpc, settled)
        _require(settled_id in json.loads(rpc("getrawnonfinalmempool")), "early SETTLE must be non-final")
        cutoff = _mine(rpc, address, pair.close_height - int(rpc("getblockcount")))
        cutoff_header = _header(rpc, cutoff)
        _require(cutoff_header["height"] == pair.close_height and cutoff_header["num_tx"] == 1
                 and cutoff_header["merkleroot"] != settled_id, "cutoff block was not coinbase-only")
        deadline = time.monotonic() + 15
        while settled_id not in json.loads(rpc("getrawmempool")):
            _require(time.monotonic() < deadline, "eligible SETTLE did not enter the ordinary pool")
            time.sleep(0.25)
        accepted["settle"] = confirmed(_mine(rpc, address), settled)
        _require(accepted["settle"]["height"] == pair.close_height + 1, "unexpected SETTLE height")
        expected_payout = tx.Output(cursor.price, payments.p2pkh_lock(payout))
        issued = LeaseState(cursor.round_id, cursor.leader, cursor.zone, pair.expiry_height)
        expected = (lease.output(issued), expected_payout)
        _require(settled.outputs == expected, "confirmed SETTLE has incorrect Lease, payout or Zone")
        consumed = ((root, 0), (free, 0), (previous, 0), (previous, 1))
        for parent, vout in consumed:
            _require(rpc("gettxout", parent.txid(), vout, "false") in ("", "null"), "expected spent outpoint")
        _require(rpc("gettxout", settled.txid(), 0, "false") not in ("", "null"), "Lease is missing at node tip")
        updated = replace(issued, zone=sha256(b"rooted changed Zone").digest())
        transferred = replace(updated, owner=buyer[2])
        renewed = replace(transferred, expiry=transferred.expiry + lease.renewal_period)
        change = (9_000, sponsor[2])
        previous, old = settled, issued
        for index, (action, new, owner) in enumerate((
            ("update", updated, bidders[2]), ("transfer", transferred, bidders[2]), ("renew", renewed, buyer),
        ), start=4):
            unsigned = lease.candidate(action, previous, root, index, new, change=change)
            actual = contracts.lease_spend(
                previous, unsigned, action, owner[1],
                owner_signer=lambda parent, candidate, input_index, digest: _fixture_signature(owner[0], digest),
                funding_parent=root, funding_signer=_funding_signer(sponsor, script.push),
            )
            if action == "renew":
                previous_owner = contracts.lease_spend(
                    previous, unsigned, action, owner[1],
                    owner_signer=lambda parent, candidate, input_index, digest: _fixture_signature(bidders[2][0], digest),
                    funding_parent=root, funding_signer=_funding_signer(sponsor, script.push),
                )
                rejected["previous_lease_owner"] = reject_script(rpc, previous_owner)
                payout = replace(unsigned.outputs[1], value=lease.renewal_price - 1)
                wrong = replace(unsigned, outputs=(unsigned.outputs[0], payout, unsigned.outputs[2]))
                rejected["wrong_renewal_payment"] = reject_script(
                    rpc, _negative_renewal(lease, wrong, previous, root, owner, sponsor, new, change),
                )
            accepted[action] = publish(actual)
            lease.check_transition(action, old, new, height=accepted[action]["height"])
            _require(lease.state(actual.outputs[0]) == new, "incorrect state in confirmed Lease")
            previous, old = actual, new

        source_bundle = _source_bundle(rpc, checkout, accepted, point_events, end_key="renew")
        next_renewal = replace(renewed, expiry=renewed.expiry + lease.renewal_period)
        unsigned = lease.candidate("renew", previous, root, 7, next_renewal)
        late = contracts.lease_spend(
            previous, unsigned, "renew", buyer[1],
            owner_signer=lambda parent, candidate, input_index, digest: _fixture_signature(buyer[0], digest),
            funding_parent=root, funding_signer=_funding_signer(sponsor, script.push),
        )
        _mine(rpc, address, renewed.expiry - 1 - int(rpc("getblockcount")))
        late_native = publish(late)
        _require(late_native["height"] == renewed.expiry, "late control did not confirm at expiry")
        try:
            lease.check_transition("renew", renewed, next_renewal, height=late_native["height"])
        except ValueError:
            _require(rpc("gettxout", previous.txid(), 0, "false") in ("", "null"),
                     "late renewal did not consume the current Lease")
        else:
            raise ValueError("YNS transition unexpectedly accepted a late renewal")
        lifecycle = {
            "lease_lock_bytes": len(settled.outputs[0].script),
            "renewal_period": lease.renewal_period, "renewal_price": lease.renewal_price,
            "last_eligible_outpoint": f"{previous.txid()}:0",
            "last_eligible_expiry": renewed.expiry, "late_renewal": late_native, "late_eligible": False,
        }

    return {
        "schema": "yns.lease-lifecycle-regtest/1",
        "status": "pass", "node": version, "image": NODE_IMAGE,
        "fourthgraph_revision": FOURTHGRAPH_REVISION,
        "scope": "fixed pay/g1 with persistent Lease, but no strict chain-level deadline or recovery",
        "chain_id": genesis, "root_outpoint": {"txid": root.txid(), "vout": 0}, "free_vout": 0,
        "minimum_opening_price_sats": program.minimum_price, "round_domain": program.round_domain.hex(),
        "round_id": cursor.round_id.hex(), "winning_price_sats": cursor.price,
        "winning_key_hash": cursor.leader.hex(), "winning_zone": cursor.zone.hex(),
        "settlement_locktime": pair.close_height, "lease_expiry_height_fixture": pair.expiry_height,
        "root_lock_bytes": len(program.root_lock), "free_lock_bytes": len(program.free_lock),
        "pair_code_sha256": sha256(pair.code).hexdigest(), "accepted": accepted, "funding": funding,
        "script_rejections": rejected, "beef_v1": source_bundle,
        "lifecycle": lifecycle,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fourthgraph", type=Path, required=True)
    args = parser.parse_args()
    try:
        with TemporaryDirectory(prefix="yns-paired-root-regtest-") as data_dir:
            receipt = run(args.fourthgraph, Path(data_dir).resolve())
    except subprocess.CalledProcessError as error:
        parser.exit(2, f"command failed: {error.stderr}\n")
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        parser.exit(2, f"regtest failed: {error}\n")
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
