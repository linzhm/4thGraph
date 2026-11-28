"""Mine payer-funded 2→2 settlements and verify receipts from direct SPV packets."""

import argparse
from functools import partial
import json
import lzma
from pathlib import Path
from time import perf_counter

from payment_cost import measure_bundle
from route_d_batch import (disclose_transaction, guard_material, leaf_statement, policy_digest, settlement_lock,
                           token_output, token_state)
from regtest_support import save
from run_inventory_wide_regtest import test_signer
from run_open_verifier_funding_regtest import approve, p2pk
from regtest_support import Regtest
from shared.script import asm, push
from shared.transaction import Input, Output, Transaction, preimage_all
from spv_payment import RegtestHeaderChain, verify_receipt
from spv_regtest import confirmed_packet, header_chain, packet_bytes, payment_packets, read_packet
from regtest_mint import RpcFailure
from run_route_a_funding_regtest import archive_packet


PREPARATION_SATS = 60_000


def _one_input(previous, vout, output, signer):
    tx = Transaction((Input(previous.txid_wire(), vout),), (output,))
    return tx.with_script(0, approve(tx, 0, previous.outputs[vout], signer))


def settlement(prep, parents, payouts, digest, signers, *, guard_parents=None, reconstruct=False, flexible=False):
    tx = Transaction((Input(prep.txid_wire(), 0), *(Input(parent.txid_wire(), vout) for parent, vout, _ in parents)),
                     tuple(token_output(digest, units, owner) for units, owner in payouts))
    final = tx.with_script(0, guard_material(tx, prep, digest, parents if guard_parents is None else guard_parents,
                                            reconstruct=reconstruct, flexible=flexible))
    preparation_witness = disclose_transaction(prep.serialize(), reconstruct=reconstruct)
    prevouts = b"".join(item.outpoint() for item in tx.inputs)
    for vin, ((parent, vout, _), sign) in enumerate(zip(parents, signers, strict=True), 1):
        previous = parent.outputs[vout]
        final = final.with_script(vin, approve(tx, vin, previous, sign) + preparation_witness
                                 + push(prevouts) + push(preimage_all(tx, vin, previous.value, previous.script)))
    return final


def receive(chain, payment, direct_parents, txid, vout, units, owner, lock, *, flexible=False):
    """Wallet-side verification. The caller supplies only the pinned lock and packet."""
    digest = policy_digest(lock)

    input_counts = (2, 3) if flexible else (3,)
    output_counts = (1, 2) if flexible else (2,)

    def authenticate(tx, previous):
        if len(tx.inputs) not in input_counts or len(tx.outputs) not in output_counts:
            return False
        verifier = tx.inputs[0]
        spent = previous[verifier.txid].outputs[verifier.vout]
        return verifier.vout == 0 and spent.script == lock

    return verify_receipt(chain, payment, direct_parents, txid_wire=bytes.fromhex(txid)[::-1],
                          vout=vout, expected_output=token_output(digest, units, owner),
                          authenticate=authenticate, activation_height=2, minimum_confirmations=2)


def leaf_control(root, digest, first, second, prep_a, prep_b):
    """Exercise the proposed proof relation on the same serialized chain vector."""
    actual = second.inputs[1].outpoint()
    quantity, claim = leaf_statement(root.txid_wire(), digest, actual, first.serialize(), prep_a.serialize())
    alternate, other = leaf_statement(root.txid_wire(), digest, Input(first.txid_wire(), 1).outpoint(),
                                      first.serialize(), prep_a.serialize())
    if (quantity, alternate) != (275, 225) or other == claim:
        raise AssertionError("a distinct selected output must produce a distinct statement")
    bad_parent = bytearray(first.serialize())
    bad_parent[50] ^= 1
    rejected = {}
    for label, parent, prep in (("changed_parent_witness", bytes(bad_parent), prep_a),
                                ("same_policy_other_preparation", first.serialize(), prep_b)):
        try:
            leaf_statement(root.txid_wire(), digest, actual, parent, prep.serialize())
        except ValueError as failure:
            rejected[label] = str(failure)
        else:
            raise AssertionError(f"leaf control accepted {label}")
    return {"scope": "host reference, without a generated proof", "actual_vout": 0, "actual_units": quantity,
            "actual_digest": claim.hex(), "alternate_vout": 1, "alternate_units": alternate,
            "alternate_digest": other.hex(), "rejections": rejected}


def run(node, out, *, third_party_preparation=False, reconstruct_parents=False):
    if node.node.call("getconnectioncount") != 0 or node.node.call("getblockcount") != 0:
        raise ValueError("use a fresh isolated regtest with Chronicle activation at height 2")
    alice, sign_alice = test_signer(21)
    bob, sign_bob = test_signer(22)
    issuer, sign_issuer = test_signer(23)
    carol, _ = test_signer(24)
    settle = partial(settlement, reconstruct=reconstruct_parents)
    second_funder, sign_second_funder = test_signer(25) if third_party_preparation else (bob, sign_bob)
    capital = node.setup(outputs=4, anchor_tag=b"BSV/CCTP/prepared-batch/v1")
    root = node.include("issuance-anchor", Transaction((Input(capital.txid_wire(), 0),),
                        (Output(20_000, p2pk(issuer)),) * 3), (capital,))
    wallets = node.include("wallet-coins", Transaction((Input(capital.txid_wire(), 1),), (
        Output(100_000, p2pk(alice)), Output(100_000, p2pk(second_funder)))), (capital,))
    lock = settlement_lock(root.txid_wire())
    digest = policy_digest(lock)
    mints = tuple(node.include(f"mint-{units}", _one_input(root, index, token_output(digest, units, owner), sign_issuer),
                               (root,)) for index, (units, owner) in enumerate(((300, alice), (200, alice), (150, bob))))
    del sign_issuer
    forged = node.include("lookalike", Transaction((Input(capital.txid_wire(), 2),),
                          (token_output(digest, 200, alice),)), (capital,))
    impostor = node.include("wrong-preparation-lock", Transaction((Input(capital.txid_wire(), 3),),
                            (Output(PREPARATION_SATS, asm("OP_1")),)), (capital,))

    prep_a = node.include("alice-preparation", _one_input(wallets, 0, Output(PREPARATION_SATS, lock), sign_alice),
                          (wallets,))
    inputs_a = ((mints[0], 0, None), (mints[1], 0, None))
    payouts_a = ((275, bob), (225, alice))
    rejected = {
        "lookalike_mint": node.reject(settle(prep_a, (inputs_a[0], (forged, 0, None)),
                                                 payouts_a, digest, (sign_alice, sign_alice))),
        "wrong_actual_preparation": node.reject(settle(impostor, inputs_a, payouts_a, digest,
                                                          (sign_alice, sign_alice))),
        "wrong_owner_signature": node.reject(settle(prep_a, inputs_a, payouts_a, digest,
                                                       (sign_bob, sign_alice))),
        "no_conservation": node.reject(settle(prep_a, inputs_a, ((276, bob), (225, alice)), digest,
                                                 (sign_alice, sign_alice))),
        "missing_slot": node.reject(settle(prep_a, inputs_a, payouts_a, digest, (sign_alice, sign_alice),
                                               guard_parents=inputs_a[:1])),
    }
    try:
        node.node.submit(settle(prep_a, (inputs_a[0], inputs_a[0]), ((275, bob), (325, alice)), digest,
                                    (sign_alice, sign_alice)))
    except RpcFailure as failure:
        if failure.code != -26 or "bad-txns-inputs-duplicate" not in str(failure):
            raise
        rejected["duplicate_slot"] = str(failure)
    else:
        raise AssertionError("node accepted a repeated actual token outpoint")
    started = perf_counter()
    signed_a = settle(prep_a, inputs_a, payouts_a, digest, (sign_alice, sign_alice))
    time_a = perf_counter() - started
    first = node.include("alice-settlement", signed_a, (prep_a, *mints[:2]))

    def wallet_receipt(tx, units, owner):
        node.node.call("generatetoaddress", 1, node.address)
        payment, direct_parents = payment_packets(node.node, tx.txid())
        headers = header_chain(node.node)
        started = perf_counter()
        opened = receive(headers, payment, direct_parents, tx.txid(), 0, units, owner, lock)
        check_seconds = perf_counter() - started
        prior_preparation = next(parent for parent, _ in (material.open(headers) for material in direct_parents)
                                 if parent.txid_wire() == opened.transaction.inputs[0].txid)
        proof = payment.inclusion
        record = {"units": units, "txid": tx.txid(), "vout": 0, "confirmations": opened.confirmations,
                  "spend_status": opened.spend_status.value, "direct_parents": len(direct_parents),
                  "branch_and_packet_bytes": packet_bytes(payment, direct_parents),
                  "header_count": len(headers.headers), "fee_sats": opened.fee,
                  "verification_seconds": check_seconds, "block_height": proof.height,
                  "block_header_hex": proof.header.hex(), "leaf_index": proof.index,
                  "merkle_siblings_wire": [sibling.hex() for sibling in proof.siblings]}
        return opened, prior_preparation, record, (headers, payment, direct_parents)

    bob_received, prior_preparation, bob_receipt, _ = wallet_receipt(first, 275, bob)
    assert token_state(bob_received.transaction.outputs[0], digest) == (275, bob)
    if third_party_preparation:
        rejected["wrong_preparation_funder_signature"] = node.reject(
            _one_input(wallets, 1, Output(PREPARATION_SATS, lock), sign_bob))
    prep_b = node.include("bob-preparation", _one_input(wallets, 1, Output(PREPARATION_SATS, lock),
                                                        sign_second_funder), (wallets,))
    inputs_b = ((bob_received.transaction, 0, prior_preparation), (mints[2], 0, None))
    payouts_b = ((350, carol), (75, bob))
    rejected["wrong_predecessor_preparation"] = node.reject(settle(
        prep_b, inputs_b, payouts_b, digest, (sign_bob, sign_bob),
        guard_parents=((bob_received.transaction, 0, prep_b), inputs_b[1])))
    rejected["wrong_predecessor_vout"] = node.reject(settle(
        prep_b, ((bob_received.transaction, 1, prior_preparation), inputs_b[1]), payouts_b, digest, (sign_alice, sign_bob)))
    rejected["wrong_parent_opening"] = node.reject(settle(
        prep_b, inputs_b, payouts_b, digest, (sign_bob, sign_bob), guard_parents=(inputs_a[0], inputs_b[1])))
    started = perf_counter()
    signed_b = settle(prep_b, inputs_b, payouts_b, digest, (sign_bob, sign_bob))
    time_b = perf_counter() - started
    second = node.include("bob-settlement", signed_b, (prep_b, bob_received.transaction, mints[2]))
    _, _, carol_receipt, (headers, payment, direct_parents) = wallet_receipt(second, 350, carol)
    if second.inputs[1].outpoint() != bob_received.outpoint or prep_a.txid_wire() == prep_b.txid_wire():
        raise AssertionError("Bob's distinct preparation must settle the verified receipt outpoint")
    offline_rejections = {}
    for label, candidate, inputs, quantity in (
        ("wrong_amount", payment, direct_parents, 351),
        ("missing_parent", payment, direct_parents[:-1], 350),
        ("unsettled_preparation", confirmed_packet(node.node, prep_b.txid()), (), 350),
    ):
        try:
            actual_txid = candidate.open(headers)[0].txid()
            receive(headers, candidate, inputs, actual_txid, 0, quantity, carol, lock)
        except ValueError as failure:
            offline_rejections[label] = str(failure)
        else:
            raise AssertionError(f"wallet accepted {label}")
    first_settlement_bytes = len(first.serialize())
    second_settlement_bytes = len(second.serialize())
    parent_byte_sizes = [len(parent.serialize()) for parent in mints]
    prep_bytes = len(prep_a.serialize())
    names_and_txes = {"root": root, "wallet-funding": wallets, "prep-a": prep_a, "first": first,
                     "prep-b": prep_b, "second": second, **{f"mint-{i}": tx for i, tx in enumerate(mints)}}
    for name, record in names_and_txes.items():
        (out / f"{name}.hex").write_text(record.serialize().hex() + "\n")
    return {
        "scope": "Native Script, payer-funded preparation, exact conservation and parent opening."
                 " Transfers supply each direct token parent, either literally or by reconstruction.",
        "reconstruct_parents": reconstruct_parents,
        "settlement_lock": {"bytes": len(lock), "policy_digest": digest.hex()},
        "token_lock_bytes": len(first.outputs[0].script),
        "cost": measure_bundle(preparation=(prep_a, prep_b), settlement=(first, second),
                               verifier_funding=(), payment=()),
        "bootstrap_cost": measure_bundle(issuance=(root, *mints), test_wallet_funding=(wallets,)),
        "payment_costs": [measure_bundle(preparation=(prepared,), settlement=(paid,))
                          for prepared, paid in ((prep_a, first), (prep_b, second))],
        "direct_parent_raw_bytes": [sum(parent_byte_sizes[:2]), first_settlement_bytes + parent_byte_sizes[2]],
        "prior_preparation_raw_bytes": [0, prep_bytes],
        "settlement_history_growth_bytes": second_settlement_bytes - first_settlement_bytes,
        "first_settlement_unlocking_bytes": sum(len(vin.script) for vin in first.inputs),
        "first_settlement_unlocking_bytes_repeated_in_second": (
            sum(len(vin.script) for vin in first.inputs) if not reconstruct_parents else None),
        "witness_preparation_seconds": [time_a, time_b], "zk_proof_seconds": [0, 0],
        "receipts": [bob_receipt, carol_receipt], "rejections": rejected,
        "offline_rejections": offline_rejections,
        "succinct_leaf_control": leaf_control(root, digest, first, second, prep_a, prep_b),
        "authorized_payment_keys": [alice.hex(), bob.hex()], "issuer_signer_during_payments": False,
        "preparation_funders": [alice.hex(), second_funder.hex()],
        "third_party_preparation": third_party_preparation,
        "confirmation_timings": node.confirmation_timings, **node.evidence,
    }


def replay(archive, summary):
    chain = RegtestHeaderChain(tuple(bytes.fromhex(header) for header in archive["headers"]))
    records = summary["transactions"]
    root = bytes.fromhex(records["issuance-anchor"]["txid"])[::-1]
    lock = settlement_lock(root)
    previous = None
    for label, units, signer in (("alice-settlement", 275, 22), ("bob-settlement", 350, 24)):
        txid = records[label]["txid"]
        packet_key = label if label in archive["packets"] else txid
        packet, *parents = (read_packet(chain, item) for item in archive["packets"][packet_key])
        receipt = receive(chain, packet, parents, records[label]["txid"], 0, units, test_signer(signer)[0], lock)
        if previous is not None and receipt.transaction.inputs[1].outpoint() != previous.outpoint:
            raise ValueError("the second settlement did not spend the first accepted output")
        previous = receipt
        print(receipt.transaction.txid(), receipt.confirmations, units)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node-url")
    parser.add_argument("--cookie", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--third-party-preparation", action="store_true")
    parser.add_argument("--reconstruct-parents", action="store_true")
    args = parser.parse_args()
    if args.replay:
        if not args.archive:
            parser.error("offline replay requires --archive and --replay SUMMARY")
        with lzma.open(args.archive, "rt") as stream:
            replay(json.load(stream), json.loads(args.replay.read_text()))
        return
    if not (args.node_url and args.cookie and args.out):
        parser.error("a new trial requires --node-url, --cookie and --out")
    args.out.mkdir(parents=True, exist_ok=True)
    if args.archive and args.archive.exists():
        parser.error("the archive file already exists")
    node = Regtest(args.node_url, args.cookie)
    summary = run(node, args.out, third_party_preparation=args.third_party_preparation,
                  reconstruct_parents=args.reconstruct_parents)
    save(args.out / "summary.json", summary)
    if args.archive:
        chain = header_chain(node.node)
        archive = {"headers": [header.hex() for header in chain.headers], "packets": {}}
        for label in ("alice-settlement", "bob-settlement"):
            payment, parents = payment_packets(node.node, summary["transactions"][label]["txid"])
            archive["packets"][label] = [archive_packet(item) for item in (payment, *parents)]
        with lzma.open(args.archive, "xt") as stream:
            json.dump(archive, stream, separators=(",", ":"))


if __name__ == "__main__":
    main()
