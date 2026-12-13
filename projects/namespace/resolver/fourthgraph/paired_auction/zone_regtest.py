#!/usr/bin/env python3
"""Confirm a parent Zone and independent delegated Lease in one isolated BSV chain view."""

import argparse
from copy import deepcopy
from dataclasses import replace
from hashlib import new, sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic_ns

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

# The YNS chain-evidence and node helpers are independent of namespace code.
YNS_ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(YNS_ROOT / "python"), str(YNS_ROOT / "fourthgraph")]
from replay_transfer_regtest import (
    NODE_IMAGE, _block, _broadcast, _mine, _node, _regtest_address, _require,
)
from yns_fourthgraph import FOURTHGRAPH_REVISION
from yns_namespace import approved_operation, load_namespace
from yns_beef import export_beef_v1
from yns_bsv_lookup import _request
from yns_gossip import ConfirmedEvents
from yns_lease_lineage import LeaseSourceVerifier
from yns_outpoint_observation import verify_lease_coverage


PARENT_NAME = "mo"
CHILD_NAME = "pay.mo"
CHILD_BIDDER_SCALAR = 21  # Deterministic public regtest fixture key only.


# Public, deterministic regtest keys; never use with real funds.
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


def _lease_signer(contracts, previous, candidate, action, owner, funding, sponsor, push):
    return contracts.lease_spend(
        previous, candidate, action, owner[1],
        owner_signer=lambda parent, frozen, index, digest: _fixture_signature(owner[0], digest),
        funding_parent=funding, funding_signer=_funding_signer(sponsor, push),
    )


def _approved_namespace():
    names = ("YNS_NAMESPACE_PAIR_MANIFEST", "YNS_NAMESPACE_PAIR_SHA256",
             "YNS_NAMESPACE_LEASE_MANIFEST", "YNS_NAMESPACE_LEASE_SHA256")
    values = [os.environ.get(name) for name in names]
    if any(not value for value in values):
        raise ValueError("set separately approved pair and Lease manifest paths and SHA-256 digests")
    return Path(values[0]).resolve(strict=True), values[1], Path(values[2]).resolve(strict=True), values[3]


def broadcast(rpc, transaction):
    return _broadcast(rpc, {"txid": transaction.txid(), "transaction_hex": transaction.serialize().hex()})


def _header(rpc, block_hash):
    metadata = json.loads(rpc("getblockheader", block_hash, "true"))
    _require(metadata["hash"] == block_hash and metadata["confirmations"] > 0,
             "expected a header on the active regtest branch")
    _require(type(metadata["num_tx"]) is int and metadata["num_tx"] > 0,
             "expected a transaction count from the validating regtest node")
    return metadata


def _outpoint(transaction):
    return {"txid": transaction.txid(), "vout": 0}


def _record(relative, kind, value):
    return {"key": {"relative": relative, "kind": kind}, "value": value}


def _zone_root(records, binary):
    reply = _request({"command": "zone_root", "records": records}, "native", binary)
    return bytes.fromhex(reply["zone"])


def _rules(program, lease):
    hashes = b"".join(sha256(code).digest() for code in (program.root_lock, program.pair.code, lease.code))
    return sha256(b"YNS/leased-zone/rules/v1\0" + hashes).hexdigest()


def _point_event(rpc, block_hash, transaction):
    txid = transaction.txid()
    proof = json.loads(rpc("getmerkleproof2", block_hash, txid, "true"))
    raw = transaction.serialize().hex()
    _require(proof["target"] == block_hash and proof["txOrId"] == raw and proof["index"] > 0,
             "point proof does not confirm the actual scoped transaction")
    return {"block_hash": block_hash, "position": proof["index"], "transaction_hex": raw,
            "siblings": [item for item in proof["nodes"] if item != "*"]}


def _fund_root(rpc, program, coinbase_height, miner, owner, sponsor, price, maintenance_outputs,
               *, bid_funding=None):
    pair = program.pair
    block = rpc("getblockhash", coinbase_height)
    header = _header(rpc, block)
    _require(header["num_tx"] == 1, "expected a separate coinbase funding input for each Root")
    coinbase = pair.tx.Transaction.parse(bytes.fromhex(rpc("getrawtransaction", header["merkleroot"], "false")))
    outputs = [pair.tx.Output(program.root_amount, program.root_lock),
               pair.tx.Output(price + 10_000, pair.payments.p2pk_lock(owner[1]))]
    outputs.extend(pair.tx.Output(20_000, pair.payments.p2pk_lock(sponsor[1]))
                   for _ in range(maintenance_outputs))
    if bid_funding is not None:
        bidder_key, bid_price = bid_funding
        outputs.append(pair.tx.Output(bid_price + 10_000, pair.payments.p2pk_lock(bidder_key)))
    change = coinbase.outputs[0].value - sum(output.value for output in outputs) - 10_000
    _require(change > 0, "coinbase cannot fund the selected root and fee")
    outputs.append(pair.tx.Output(change, pair.payments.p2pkh_lock(miner[2])))
    unsigned = pair.tx.Transaction((pair.tx.Input(coinbase.txid_wire(), 0),), tuple(outputs))
    previous = coinbase.outputs[0]
    digest = pair.tx.hash256(pair.tx.preimage_forkid(unsigned, 0, previous.value, previous.script, 0x41))
    witness = _funding_signer(miner, pair.script.push, pubkey=True)(coinbase, unsigned, 0, digest)
    return unsigned.with_script(0, witness)


def _snapshot(checkout, program, lease, target, checkpoint, selected, points, coverage, lanes, *, expired=()):
    height, block_hash, _ = target
    headers = [row[2]["header_hex"] for row in selected if row[0] <= height]
    counts = {row[1]: row[2]["num_tx"] for row in selected if row[0] <= height}
    producer, verifier_feed = (ConfirmedEvents(checkpoint, checkout) for _ in range(2))
    for feed in (producer, verifier_feed):
        feed.register_branch(headers, counts, target=block_hash)
    result = {"target": block_hash, "height": height, "checkpoint": checkpoint,
              "headers": headers, "transaction_counts": counts}
    for role, path, records in lanes:
        ids = [transaction.txid() for transaction in path]
        for txid in ids:
            _require(producer.ingest(points[txid])["txid"] == txid, "selected BEEF event changed its transaction ID")
        beef = export_beef_v1(producer, target=block_hash, txids=ids)
        root, endpoint = _outpoint(path[0]), _outpoint(path[-1])
        verifier = LeaseSourceVerifier(root_outpoint=root, program=program, lease=lease)
        source = verifier.advance(beef, verifier_feed, target=block_hash, final_outpoint=endpoint)
        _, _, (created, _) = verifier.lease_candidate(verifier_feed, target=block_hash)
        blocks = [coverage[block_height] for block_height in range(created, height + 1)]
        status = verify_lease_coverage(verifier, verifier_feed, target=block_hash, blocks=blocks)
        expected_status = "expired" if role in expired else "current"
        _require(status["status"] == expected_status and status["observed_outpoint"] == endpoint
                 and not status["spends"], f"{role} Lease does not have expected status {expected_status}")
        if expected_status == "current":
            _require(status["lease"]["zone_root"] == source["zone_root"],
                     f"{role} Zone differs from its verified source")
        result[role] = {"root_outpoint": root, "lease_outpoint": endpoint, "beef": beef.hex(),
                        "blocks": blocks, "records": records}
    return result


def _coverage_block(rpc, block_hash, header, tx):
    if header["num_tx"] != 1:
        return _block(rpc, block_hash, tx)[1]
    # The authenticated count fixes the sole raw transaction's boundary.
    # The coverage verifier later checks that transaction against the Merkle root.
    native = rpc("getblock", block_hash, 0)
    prefix = header["header_hex"] + tx.compact(1).hex()
    _require(native.startswith(prefix), "single-transaction block disagrees with the selected header")
    return {"header_hex": header["header_hex"], "transactions": [native[len(prefix):]]}


@approved_operation
def run(checkout, binary, data_dir, *, check_expiry=False, child_policy=None, child_successor_policy=None,
        child_index=None, child_bid=False, child_static_a=None, on_view=None, before_child_update=None,
        approve_child_transition=None, on_node_name=None, on_node_view=None, child_renewal=False,
        parent_extra_records=(), child_extra_records=()):
    """Run the isolated node fixture, optionally observing the child's Lease transitions.

    The view callback receives phase, verified snapshot, and local confirmation
    observation time while the node remains at that phase's tip. The second
    callback receives the signed policy update's outpoint before broadcast.
    An optional test-only transition callback receives the exact unsigned
    candidate and signer digest before either local fixture key is used. It
    must return the candidate's SHA-256 identifier to permit signing.
    """
    # Deterministic public fixture keys, isolated from network and live funds.
    miner, issuer, parent_owner, child_opener, sponsor, new_owner, child_key, shadow_key = (
        _key(scalar) for scalar in (1, 17, 19, 20, 23, 24, 25, 26)
    )
    _require(type(child_bid) is bool, "child_bid must be a boolean")
    child_bidder = _key(CHILD_BIDDER_SCALAR) if child_bid else None
    child_owner = child_bidder or child_opener
    child_buyer = _key(27) if child_successor_policy is not None else None
    child_records = [_record("api", "KEY", child_key[1].hex()), *child_extra_records]
    if child_static_a is not None:
        child_records.append(_record("api", "A", child_static_a))
    if child_index is not None:
        child_records.append(_record("@", "YNSINDEX", child_index))
    _require(child_successor_policy is None or not check_expiry,
             "child policy transfer and expiry require separate fixture runs")
    _require(type(child_renewal) is bool and
             (not child_renewal or (child_successor_policy is None and not check_expiry and
                                      before_child_update is None and approve_child_transition is not None)),
             "interactive renewal requires its own approved fixture run")
    _require(child_successor_policy is not None or child_renewal or
             (on_view is None and before_child_update is None and on_node_view is None),
             "live child hooks require a successor policy or interactive renewal")
    if child_policy is not None:
        child_records.append(_record("@", "YNSOFFLINE", child_policy))
    child_zone = _zone_root(child_records, binary)
    parent_initial_zone = _zone_root([], binary)
    price = 100_001
    bid_price = (11 * price + 9) // 10  # The fixed-slot script uses a ten percent minimum step.
    (data_dir / "bitcoin.conf").write_text("checknonfinalfreq=200\n", encoding="utf-8")
    namespace = load_namespace(checkout)
    approvals = _approved_namespace()
    lease = namespace.compile_lease(renewal_recipient=issuer[2])
    with _node(data_dir, on_name=on_node_name) as (rpc, version):
        _require(rpc("getblockcount") == "0", "isolated node must start at genesis")
        genesis = rpc("getblockhash", 0)
        program = namespace.compile_root(chain_id=bytes.fromhex(genesis), payout_hash=issuer[2],
                                         lease_code=lease.code, credential_amount=22_000)
        pair = program.pair
        contracts = namespace.NamespaceContracts(*approvals, program=program, lease=lease)
        address = _regtest_address(miner[2], pair.tx.hash256)
        checkpoint = {"block_hash": _mine(rpc, address, 101), "height": 101}
        points = {}
        confirmed_at = {}

        def confirm(*transactions):
            for transaction in transactions:
                broadcast(rpc, transaction)
            block_hash = _mine(rpc, address)
            if on_view is not None:
                confirmed_at[block_hash] = monotonic_ns()
            for transaction in transactions:
                points[transaction.txid()] = _point_event(rpc, block_hash, transaction)
            return block_hash

        parent_root = _fund_root(rpc, program, 1, miner, parent_owner, sponsor, price, 2)
        confirm(parent_root)
        maintenance_outputs = 2 if child_successor_policy is not None else int(check_expiry or child_renewal)
        child_root = _fund_root(rpc, program, 2, miner, child_opener, sponsor, price, maintenance_outputs,
                                bid_funding=(child_bidder[1], bid_price) if child_bidder is not None else None)
        confirm(child_root)
        _require(parent_root.inputs[0].outpoint() != child_root.inputs[0].outpoint(),
                 "parent and child must use separately funded Root transactions")

        def opening(root, owner, zone):
            free = program.allocation_witness(program.allocate(root), root)
            confirm(free)
            state = program.first_state(free, owner[2], zone, price)
            started = program.opening_witness(program.opening(free, root, state, funding_vout=1), free, root,
                                               _funding_signer(owner, pair.script.push), state)
            return free, started, state, confirm(started)

        parent_free, parent_open, parent_state, _ = opening(parent_root, parent_owner, parent_initial_zone)
        child_free, child_open, child_state, child_open_block = opening(child_root, child_opener, child_zone)
        child_final_pair = child_open
        child_auction = None
        if child_bidder is not None:
            next_state = replace(child_state, leader=child_bidder[2], price=bid_price)
            funding_vout = 2 + maintenance_outputs
            proposal = pair.bid(child_open, child_root, child_state, next_state, funding_vout=funding_vout)
            bid = contracts.pair_spend(child_open, proposal, "bid", funding_parent=child_root,
                                       funding_signer=_funding_signer(child_bidder, pair.script.push))
            bid_block = confirm(bid)
            open_height = _header(rpc, child_open_block)["height"]
            bid_height = _header(rpc, bid_block)["height"]
            _require(open_height < bid_height <= pair.close_height
                     and bid.outputs[2] == pair.tx.Output(price, pair.payments.p2pkh_lock(child_opener[2])),
                     "confirmed BID must follow OPEN and refund the actual prior bidder")
            child_final_pair, child_state = bid, next_state
            child_auction = {"open": {"txid": child_open.txid(), "height": open_height, "block_hash": child_open_block},
                             "bid": {"txid": bid.txid(), "height": bid_height, "block_hash": bid_block,
                                     "wire_bytes": len(bid.serialize()),
                                     "funding_outpoint": {"txid": child_root.txid(), "vout": funding_vout}},
                             "opening_price_sats": price, "winning_price_sats": bid_price,
                             "winner_hash160": child_bidder[2].hex()}

        # The settlement witness has no funding input or participant signing key.
        parent_settle = contracts.pair_spend(parent_open, pair.settlement(parent_open, parent_state), "settle")
        child_settle = contracts.pair_spend(child_final_pair, pair.settlement(child_final_pair, child_state), "settle")
        # At this tip normal submission of both time-locked SETTLEs is already final.
        _mine(rpc, address, pair.close_height + 1 - int(rpc("getblockcount")))
        settled_block = confirm(parent_settle, child_settle)
        settled_height = _header(rpc, settled_block)["height"]
        issued_parent = lease.state(parent_settle.outputs[0])
        issued_child = lease.state(child_settle.outputs[0])
        _require(issued_child.zone == child_zone and issued_child.owner == child_owner[2],
                 "child SETTLE must deliver the Rust-computed Zone to the winning holder")
        if child_auction is not None:
            coin = json.loads(rpc("gettxout", child_settle.txid(), 0, "false") or "null")
            _require(coin is not None and coin["bestblock"] == settled_block
                     and coin["scriptPubKey"]["hex"] == child_settle.outputs[0].script.hex()
                     and child_settle.outputs[1] == pair.tx.Output(bid_price, pair.payments.p2pkh_lock(issuer[2]))
                     and all(rpc("gettxout", child_final_pair.txid(), role, "false") in ("", "null")
                             for role in (0, 1)), "native SETTLE must consume the winning pair and pay the winning price")
            child_auction["settle"] = {"txid": child_settle.txid(), "height": settled_height,
                                       "block_hash": settled_block, "wire_bytes": len(child_settle.serialize())}
        rules = _rules(program, lease)
        edge = {
            "parent_round_id": issued_parent.round_id.hex(),
            "child_root": _outpoint(child_root),
            "child_round_id": issued_child.round_id.hex(),
            "child_rules": rules,
        }
        parent_records = [
            _record("www", "A", "192.0.2.10"),
            _record("pay", "YNSDELEGATION", json.dumps(edge, separators=(",", ":"))),
            _record("api.pay", "KEY", shadow_key[1].hex()),
            *parent_extra_records,
        ]
        updated = replace(issued_parent, zone=_zone_root(parent_records, binary))
        transferred = replace(updated, owner=new_owner[2])
        change = (9_000, sponsor[2])
        update_unsigned = lease.candidate("update", parent_settle, parent_root, 2, updated, change=change)
        update = _lease_signer(contracts, parent_settle, update_unsigned, "update", parent_owner,
                               parent_root, sponsor, pair.script.push)
        before = confirm(update)
        transfer_unsigned = lease.candidate("transfer", update, parent_root, 3, transferred, change=change)
        transfer = _lease_signer(contracts, update, transfer_unsigned, "transfer", parent_owner,
                                 parent_root, sponsor, pair.script.push)
        after = confirm(transfer)
        _require(lease.state(update.outputs[0]) == updated and lease.state(transfer.outputs[0]) == transferred,
                 "confirmed parent transfer must preserve the committed Zone and change its owner")

        selected, by_hash, covered = [], {}, {}

        def refresh_chain():
            first = checkpoint["height"] + len(selected) + 1
            for height in range(first, int(rpc("getblockcount")) + 1):
                block_hash = rpc("getblockhash", height)
                metadata = _header(rpc, block_hash)
                _require(metadata["height"] == height, "selected header reports a different height")
                header = {**metadata, "header_hex": rpc("getblockheader", block_hash, "false")}
                by_hash[block_hash] = (height, block_hash, header)
                selected.append(by_hash[block_hash])
                if height >= settled_height:
                    covered[height] = _coverage_block(rpc, block_hash, header, pair.tx)

        def snapshot(tip, lanes, *, expired=()):
            return _snapshot(checkout, program, lease, by_hash[tip], checkpoint, selected, points, covered,
                             lanes, expired=expired)

        def observe(phase, tip, lanes, **extra):
            if on_view is None and on_node_view is None:
                return None
            refresh_chain()
            _require(selected[-1][1] == tip, "unexpected tip for live child Lease phase")
            result = snapshot(tip, lanes)
            payload = {"chain_id": genesis, "rules": rules, "child_auction": child_auction, **result, **extra}
            if on_view is not None:
                on_view(phase, deepcopy(payload), confirmed_at[tip])
            if on_node_view is not None:
                on_node_view(phase, deepcopy(payload), rpc)
            return result

        parent_prefix = [parent_root, parent_free, parent_open, parent_settle, update]
        parent = ("parent", parent_prefix + [transfer], parent_records)
        child_path = [child_root, child_free, child_open]
        if child_auction is not None:
            child_path.append(child_final_pair)
        child_path.append(child_settle)
        child = ("child", child_path, child_records)
        first_phase = "before_child_renewal" if child_renewal else "before_child_transfer"
        final = observe(first_phase, after, [parent, child])
        expiry_tip = None
        child_transfer_tip = None
        child_update_tip = None
        renewal_tip = None
        renewed_snapshot = None
        transferred_snapshot = None
        updated_snapshot = None
        if child_successor_policy is not None:
            new_child = replace(issued_child, owner=child_buyer[2])
            request = lease.candidate("transfer", child_settle, child_root, 2, new_child, change=change)
            if approve_child_transition is not None:
                prepared = contracts.prepare_lease(child_settle, request, "transfer", child_owner[1],
                                                   funding_parent=child_root)
                candidate_id = sha256(request.serialize()).hexdigest()
                details = {"operation": "transfer", "candidate_id": candidate_id,
                           "unsigned_tx": request.serialize().hex(), "owner_digest": prepared["digest"],
                           "lease_input": _outpoint(child_settle),
                           "funding_input": {"txid": child_root.txid(), "vout": 2},
                           "old_owner": issued_child.owner.hex(), "new_owner": new_child.owner.hex(),
                           "round_id": new_child.round_id.hex(), "zone_root": new_child.zone.hex(),
                           "expiry_height": new_child.expiry,
                           "fee_sats": child_settle.outputs[0].value + child_root.outputs[2].value
                                       - sum(output.value for output in request.outputs)}
                _require(approve_child_transition("transfer", details) == candidate_id,
                         "test holder did not approve the exact transfer candidate")
            child_transfer = _lease_signer(contracts, child_settle, request, "transfer", child_owner,
                                           child_root, sponsor, pair.script.push)
            child_transfer_tip = confirm(child_transfer)
            transfer_height = _header(rpc, child_transfer_tip)["height"]
            lease.check_transition("transfer", issued_child, new_child, height=transfer_height)
            _require(lease.state(child_transfer.outputs[0]) == new_child
                     and rpc("gettxout", child_settle.txid(), 0, "false") in ("", "null"),
                     "expected the signed child successor to consume the initial control output")
            transferred_child = ("child", child_path + [child_transfer], child_records)
            transferred_snapshot = observe("after_child_transfer", child_transfer_tip, [parent, transferred_child])
            # The existing TRANSFER path preserves the Zone commitment. Rotate
            # the publisher using a separate UPDATE signed by the new owner.
            new_records = [record for record in child_records if record["key"]["kind"] != "YNSOFFLINE"]
            new_records.append(_record("@", "YNSOFFLINE", child_successor_policy))
            new_policy = replace(new_child, zone=_zone_root(new_records, binary))
            request = lease.candidate("update", child_transfer, child_root, 3, new_policy, change=change)
            if approve_child_transition is not None:
                prepared = contracts.prepare_lease(child_transfer, request, "update", child_buyer[1],
                                                   funding_parent=child_root)
                candidate_id = sha256(request.serialize()).hexdigest()
                details = {"operation": "update", "candidate_id": candidate_id,
                           "unsigned_tx": request.serialize().hex(), "owner_digest": prepared["digest"],
                           "lease_input": _outpoint(child_transfer),
                           "funding_input": {"txid": child_root.txid(), "vout": 3},
                           "old_owner": new_child.owner.hex(), "new_owner": new_policy.owner.hex(),
                           "round_id": new_policy.round_id.hex(), "zone_root": new_policy.zone.hex(),
                           "expiry_height": new_policy.expiry,
                           "fee_sats": child_transfer.outputs[0].value + child_root.outputs[3].value
                                       - sum(output.value for output in request.outputs)}
                _require(approve_child_transition("update", details) == candidate_id,
                         "test holder did not approve the exact policy update candidate")
            child_update = _lease_signer(contracts, child_transfer, request, "update", child_buyer,
                                         child_root, sponsor, pair.script.push)
            if before_child_update is not None:
                before_child_update(_outpoint(child_update))
            child_update_tip = confirm(child_update)
            _require(lease.state(child_update.outputs[0]) == new_policy,
                     "expected the new holder to install the new signed Zone policy")
            updated_child = ("child", child_path + [child_transfer, child_update], new_records)
            updated_snapshot = observe("after_child_policy_update", child_update_tip, [parent, updated_child])
        if check_expiry or child_renewal:
            renewed = replace(issued_child, expiry=issued_child.expiry + lease.renewal_period)
            request = lease.candidate("renew", child_settle, child_root, 2, renewed, change=change)
            if child_renewal:
                prepared = contracts.prepare_lease(child_settle, request, "renew", child_owner[1],
                                                   funding_parent=child_root)
                candidate_id = sha256(request.serialize()).hexdigest()
                payment = request.outputs[1]
                details = {"operation": "renew", "candidate_id": candidate_id,
                           "unsigned_tx": request.serialize().hex(), "owner_digest": prepared["digest"],
                           "lease_input": _outpoint(child_settle),
                           "funding_input": {"txid": child_root.txid(), "vout": 2},
                           "owner_hash160": renewed.owner.hex(), "round_id": renewed.round_id.hex(),
                           "zone_root": renewed.zone.hex(), "old_expiry_height": issued_child.expiry,
                           "expiry_height": renewed.expiry,
                           "effective_expiry_height": min(transferred.expiry, renewed.expiry),
                           "payment": {"vout": 1, "sats": payment.value, "script_pubkey": payment.script.hex()},
                           "fee_sats": child_settle.outputs[0].value + child_root.outputs[2].value
                                       - sum(output.value for output in request.outputs)}
                _require(approve_child_transition("renew", details) == candidate_id,
                         "test holder did not approve the exact renewal candidate")
            renewal = _lease_signer(contracts, child_settle, request, "renew", child_owner,
                                    child_root, sponsor, pair.script.push)
            renewal_block = confirm(renewal)
            renewed_height = _header(rpc, renewal_block)["height"]
            lease.check_transition("renew", issued_child, renewed, height=renewed_height)
            renewal_payment = pair.tx.Output(lease.renewal_price, pair.payments.p2pkh_lock(lease.renewal_recipient))
            _require(lease.state(renewal.outputs[0]) == renewed and renewal.outputs[1] == renewal_payment
                     and rpc("gettxout", child_settle.txid(), 0, "false") in ("", "null")
                     and renewed_height < transferred.expiry < renewed.expiry,
                     "expected a paid renewal consuming the old output and extending the child Lease")
            renewed_child = ("child", child_path + [renewal], child_records)
            if child_renewal:
                renewal_tip = renewal_block
                renewed_snapshot = observe("after_child_renewal", renewal_tip, [parent, renewed_child],
                                           child_expiry_height=renewed.expiry)
            if check_expiry:
                expiry_tip = _mine(rpc, address, transferred.expiry - renewed_height)
                parent_coin = json.loads(rpc("gettxout", transfer.txid(), 0, "false") or "null")
                _require(parent_coin is not None and parent_coin["bestblock"] == expiry_tip,
                         "expired parent output must remain unspent in the selected node view")

        refresh_chain()
        _require(selected[-1][1] == (child_update_tip or renewal_tip or expiry_tip or after),
                 "unexpected selected regtest tip")
        prior = snapshot(before, [("parent", parent_prefix, parent_records), child])
        final = final or snapshot(after, [parent, child])
        extra = {}
        if child_auction is not None:
            extra["child_auction"] = child_auction
        if child_transfer_tip is not None:
            extra["after_child_transfer"] = transferred_snapshot or snapshot(child_transfer_tip, [parent, transferred_child])
            extra["after_child_policy_update"] = updated_snapshot or snapshot(child_update_tip, [parent, updated_child])
        if renewal_tip is not None:
            extra["after_child_renewal"] = renewed_snapshot or snapshot(renewal_tip, [parent, renewed_child])
        if expiry_tip is not None:
            extra["after_expiry"] = snapshot(expiry_tip, [parent, renewed_child], expired=("parent",))

    return {
        "schema": "yns.zone-regtest/1", "status": "pass", "node": version, "image": NODE_IMAGE,
        "fourthgraph_revision": FOURTHGRAPH_REVISION, "chain_id": genesis, "rules": rules,
        "names": {"parent": PARENT_NAME, "child": CHILD_NAME},
        **final, "before_transfer": prior, **extra,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fourthgraph", type=Path, required=True)
    parser.add_argument("--binary", type=Path, required=True, help="native YNS reference executable")
    parser.add_argument("--check-expiry", action="store_true", help="also confirm child renewal and advance to parent expiry")
    parser.add_argument("--child-bid", action="store_true", help="confirm a funded BID before settling the child auction")
    args = parser.parse_args(argv)
    try:
        with TemporaryDirectory(prefix="yns-zone-regtest-") as data_dir:
            receipt = run(args.fourthgraph, args.binary.resolve(), Path(data_dir).resolve(), check_expiry=args.check_expiry,
                          child_bid=args.child_bid)
    except subprocess.CalledProcessError as error:
        parser.exit(2, f"command failed: {error.stderr}\n")
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        parser.exit(2, f"zone regtest failed: {error}\n")
    print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
