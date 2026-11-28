"""Measure exact Chronicle Script reconstruction of open verifier funding."""

import argparse
from dataclasses import replace
from hashlib import sha256
import json
import lzma
from pathlib import Path
from time import perf_counter

from covenant_backtrace import PAYMENT_BYTES, parent_layout
from payment_cost import measure_bundle
from public_inputs import verification_key_point
from route_a_funding import reconstruction_script
from regtest_support import save
from run_inventory_wide_regtest import test_signer
from run_open_verifier_funding_regtest import approve, p2pk
from regtest_support import Regtest
from shared.script import asm, number, push
from shared.transaction import Input, Output, Transaction, preimage_all
from snarkjs_adapter import load_artifacts
from spv_payment import RegtestHeaderChain, TxInclusion, verify_receipt
from spv_regtest import header_chain, packet_bytes
from transfer import shared_guard_lock, verifier_input_guard
from verifier import locking_script, unlocking_fields, unlocking_script
from wallet_receipt import BlockInclusion


def payment(verifier, guard, holders, proof_witness, owner, sign, *,
            reconstruction=None, version=2):
    parents = (verifier, guard, *holders)
    tx = Transaction(
        tuple(Input(parent.txid_wire(), 0) for parent in parents),
        (Output(1_000, p2pk(owner)),) * 2,
        version=version,
    )
    prevouts = b"".join(item.outpoint() for item in tx.inputs)

    def context(vin):
        previous = parents[vin].outputs[0]
        return push(prevouts) + push(preimage_all(tx, vin, previous.value, previous.script))

    program = (reconstruction if reconstruction is not None else
               reconstruction_script(verifier.serialize(), share_fragments=True))
    tx = tx.with_script(0, proof_witness).with_script(1, program + context(1))
    for vin in (2, 3):
        witness = approve(tx, vin, parents[vin].outputs[0], sign) + push(guard.serialize()) + context(vin)
        tx = tx.with_script(vin, witness)
    return tx


def included_packet(node, label, tx):
    # The sender already knows where the transaction confirmed. Build a proof
    # from that block without relying on an RPC transaction index.
    entry = node.evidence["transactions"][label]
    block = node.node.call("getblock", entry["blockhash"], 1)
    header = bytes.fromhex(node.node.call("getblockheader", entry["blockhash"], False))
    txids = tuple(bytes.fromhex(txid)[::-1] for txid in block["tx"])
    proof = BlockInclusion.from_block(header, entry["height"], txids, txids.index(tx.txid_wire()))
    return TxInclusion(tx.serialize(), proof)


def archive_packet(packet):
    return {
        "raw": packet.raw.hex(),
        "height": packet.inclusion.height,
        "index": packet.inclusion.index,
        "leaf_count": packet.inclusion.leaf_count,
        "siblings": [sibling.hex() for sibling in packet.inclusion.siblings],
    }


def verify_funding_probe(chain, probe, parents, txid, owner, verifier_lock, guard_lock):
    holder_lock = verifier_input_guard(guard_lock, input_index=1) + p2pk(owner)
    expected = (verifier_lock, guard_lock, holder_lock, holder_lock)

    def authenticate(tx, previous):
        actual = tuple(previous[txin.txid].outputs[txin.vout].script for txin in tx.inputs)
        return actual == expected

    return verify_receipt(
        chain, probe, parents, txid_wire=txid, vout=0, expected_output=Output(1_000, p2pk(owner)),
        authenticate=authenticate, activation_height=2,
    )


def verifier_script(key, public):
    # Preserve the same dynamic verifier program and proof witness as the
    # original full-disclosure comparison.
    return (
        number(public[0]) + number(public[1])
        + locking_script(key, None, projective_g1=True, projective_g2=True, reuse_constants=True)[0]
    )


def replay(archive, verifier_lock):
    chain = RegtestHeaderChain(tuple(bytes.fromhex(h) for h in archive["headers"]))

    def packet(data):
        height = data["height"]
        if type(height) is not int or not 0 <= height < len(chain.headers):
            raise ValueError("archived packet lies outside the header chain")
        inclusion = BlockInclusion(
            chain.headers[height], height, data["index"], data["leaf_count"],
            tuple(bytes.fromhex(s) for s in data["siblings"]),
        )
        return TxInclusion(bytes.fromhex(data["raw"]), inclusion)

    guard_lock = shared_guard_lock(verifier_lock)
    return [verify_funding_probe(
        chain, packet(record["payment"]), tuple(map(packet, record["parents"])),
        bytes.fromhex(record["txid"])[::-1], bytes.fromhex(record["owner"]), verifier_lock, guard_lock,
    ) for record in archive["payments"]]


def run(node, key, public, proof, *, literal_funding=False):
    if node.node.call("getconnectioncount") != 0 or node.node.call("getblockcount") != 0:
        raise ValueError("use a fresh isolated BSV regtest with Chronicle at height 2")
    verifier_lock = verifier_script(key, public)
    guard_lock = shared_guard_lock(verifier_lock)
    point = verification_key_point(key.ic, public) or (0, 0)
    proof_witness = unlocking_script((*point, *unlocking_fields(
        key, public, proof, projective_g1=True, projective_g2=True,
    )))
    wallets = [test_signer(21), test_signer(22)]  # Public regtest keys.
    setup = node.setup(outputs=4, anchor_tag=b"BSV/CCTP/route-A/funding-reconstruction/v1")
    wallet_coins = tuple(Output(1_000_000, p2pk(owner)) for owner, _ in wallets for _ in range(4))
    ordinary = node.include("wallet-coins", Transaction((Input(setup.txid_wire(), 0),), wallet_coins), (setup,))

    def fund(label, vout, out, sign):
        tx = Transaction((Input(ordinary.txid_wire(), vout),), (out,), version=1)
        return node.include(label, tx.with_script(0, approve(tx, 0, ordinary.outputs[vout], sign)), (ordinary,))

    false_funding = [
        node.include(label, Transaction((Input(setup.txid_wire(), i),),
                                        (Output(800_000, asm("OP_1")),)), (setup,))
        for i, label in enumerate(("different-verifier", "different-guard"), 1)
    ]
    same_lock = node.include("same-lock-different-verifier", Transaction(
        (Input(setup.txid_wire(), 3),), (Output(800_000, verifier_lock),),
    ), (setup,))
    measured = []
    rejections = {}
    payments, confirmations = [], []
    verifier_funding, preparation = [], [setup, ordinary]

    def encode_funding(raw):
        return push(raw) if literal_funding else reconstruction_script(raw, share_fragments=True)

    for wallet_index, (owner, sign) in enumerate(wallets):
        label = ("alice", "bob")[wallet_index]
        index = wallet_index * 4
        verifier = fund(f"{label}-verifier", index, Output(400_000, verifier_lock), sign)
        guard = fund(f"{label}-guard", index + 1, Output(300_000, guard_lock), sign)
        holder_lock = verifier_input_guard(guard_lock, input_index=1) + p2pk(owner)
        holder_labels = (f"{label}-holder-2", f"{label}-holder-3")
        holders = tuple(fund(name, index + i, Output(2_000, holder_lock), sign)
                        for i, name in enumerate(holder_labels, 2))
        raw_verifier = verifier.serialize()
        verifier_funding.extend((verifier, guard))
        preparation.extend(holders)
        started = perf_counter()
        program = encode_funding(raw_verifier)
        encode_seconds = perf_counter() - started
        tx = payment(verifier, guard, holders, proof_witness, owner, sign, reconstruction=program)
        if wallet_index == 0:
            wrong_verifier, wrong_guard = false_funding
            altered = raw_verifier[:-1] + bytes([raw_verifier[-1] ^ 1])
            rejections["modified_verifier_bytes"] = node.reject(payment(
                verifier, guard, holders, proof_witness, owner, sign,
                reconstruction=encode_funding(altered),
            ))
            rejections["correct_funding_bytes_wrong_actual_verifier"] = node.reject(payment(
                wrong_verifier, guard, holders, b"", owner, sign, reconstruction=program,
            ))
            rejections["same_lock_different_outpoint"] = node.reject(payment(
                same_lock, guard, holders, proof_witness, owner, sign, reconstruction=program,
            ))
            replaced = payment(wrong_verifier, wrong_guard, holders, b"", owner, sign).with_script(1, b"")
            rejections["both_replaced_with_other_outputs"] = node.reject(replaced)
            rejections["wrong_groth16_proof"] = node.reject(tx.with_script(
                0, asm("OP_0") + proof_witness[1 + proof_witness[0]:],
            ))
            if not literal_funding:
                rejections["legacy_version"] = node.reject(payment(
                    verifier, guard, holders, proof_witness, owner, sign, reconstruction=program, version=1,
                ))
        node.include(f"{label}-probe", tx, (verifier, guard, *holders))
        payments.append(tx)
        probe_packet = included_packet(node, f"{label}-probe", tx)
        parent_labels = (f"{label}-verifier", f"{label}-guard", *holder_labels)
        # The wallet verifier below can run with the node gone.
        parents = tuple(included_packet(node, name, parent)
                        for name, parent in zip(parent_labels, (verifier, guard, *holders), strict=True))
        confirmations.append((probe_packet, parents, tx.txid_wire(), owner))
        try:
            parent_layout(tx.serialize())
        except ValueError as failure:
            layout = str(failure)
        else:
            raise AssertionError("funding probe must not be accepted as a real token parent")
        uncompressed = payment(verifier, guard, holders, proof_witness, owner, sign,
                               reconstruction=push(raw_verifier))
        payment_bytes = len(tx.serialize())
        funder_bytes = len(raw_verifier) + len(guard.serialize())
        holder_funding_bytes = sum(len(parent.serialize()) for parent in holders)
        measured.append({
            "payer": owner.hex(),
            "txid": tx.txid(),
            "verifier_outpoint": f"{verifier.txid()}:0",
            "guard_outpoint": f"{guard.txid()}:0",
            "verifier_funding_bytes": len(raw_verifier),
            "guard_funding_bytes": len(guard.serialize()),
            "holder_preparation_bytes": holder_funding_bytes,
            "reconstruction_script_bytes": len(program),
            "prefix_copy_reconstruction_bytes": len(reconstruction_script(raw_verifier)),
            "reconstruction_seconds": encode_seconds,
            "payment_bytes": payment_bytes,
            "payment_and_funding_bytes": payment_bytes + funder_bytes,
            "payment_funding_and_holder_preparation_bytes": payment_bytes + funder_bytes + holder_funding_bytes,
            "uncompressed_payment_same_transactions_bytes": len(uncompressed.serialize()),
            "lock_bytes": [len(out.script) for out in tx.outputs],
            "unlock_bytes": [len(item.script) for item in tx.inputs],
            "previous_lock_bytes": [len(parent.outputs[0].script) for parent in (verifier, guard, *holders)],
            "prior_parent_prover_preflight": layout,
        })
    chain = header_chain(node.node)
    for record, (probe, parents, txid, owner) in zip(measured, confirmations, strict=True):
        started = perf_counter()
        receipt = verify_funding_probe(chain, probe, parents, txid, owner, verifier_lock, guard_lock)
        record["spv_validation_seconds"] = perf_counter() - started
        record["spv_packet"] = packet_bytes(probe, parents)
        record["spv_confirmations"] = receipt.confirmations
        record["spv_spend_status"] = receipt.spend_status.value
        record["fee_satoshis"] = receipt.fee
    probe, parents, txid, owner = confirmations[0]
    wallet_rejections = {}
    corrupted = replace(parents[0], raw=parents[0].raw[:-1] + bytes([parents[0].raw[-1] ^ 1]))
    for name, evidence, lock in (("missing_parent", parents[1:], verifier_lock),
                                 ("altered_parent", (corrupted, *parents[1:]), verifier_lock),
                                 ("wrong_verifier_policy", parents, b"")):
        try:
            verify_funding_probe(chain, probe, evidence, txid, owner, lock, guard_lock)
        except ValueError as failure:
            wallet_rejections[name] = str(failure)
        else:
            raise AssertionError(f"funding probe accepted {name}")
    archive = {
        "headers": [header.hex() for header in chain.headers],
        "payments": [{"txid": txid[::-1].hex(), "owner": owner.hex(),
                      "payment": archive_packet(probe), "parents": list(map(archive_packet, parents))}
                     for probe, parents, txid, owner in confirmations],
    }
    return {
        "scope": ("Open verifier-funding component confirmed with two independent payers. The proof is "
                  "a previously produced Groth16 vector, so it supplies no new proving time. Spends are "
                  "independent funding probes with ordinary outputs; they do not transfer CCTP tokens."),
        "verifier_lock_sha256": sha256(verifier_lock).hexdigest(),
        "funding_encoding": "literal" if literal_funding else "shared",
        "supported_previous_payment_bytes": PAYMENT_BYTES,
        "ordinary_wallet_setup_bytes": len(ordinary.serialize()),
        "confirmations": measured,
        "confirmed_header_bytes": 80 * len(chain.headers),
        "rejections": rejections,
        "wallet_rejections": wallet_rejections,
        "transaction_costs": measure_bundle(payment=payments, verifier_funding=verifier_funding,
                                             preparation=preparation, settlement=()),
        "confirmation_timings": node.confirmation_timings,
        **node.evidence,
    }, archive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node-url")
    parser.add_argument("--cookie", type=Path)
    parser.add_argument("--proof", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--literal-funding", action="store_true", help="push the full verifier funding transaction")
    parser.add_argument("--replay", type=Path, help="verify an XZ acceptance packet locally without RPC")
    parser.add_argument("--replay-verifier-sha256", help="independently approved compiled verifier lock digest")
    args = parser.parse_args()
    if args.replay_verifier_sha256:
        if args.replay is None or args.proof is not None:
            parser.error("supply exactly one replay verifier source")
        with lzma.open(args.replay, "rt", encoding="utf-8") as stream:
            archive = json.load(stream)
        first = archive["payments"][0]
        wire = Transaction.parse(bytes.fromhex(first["payment"]["raw"])).inputs[0]
        parents = (Transaction.parse(bytes.fromhex(item["raw"])) for item in first["parents"])
        verifier = next((tx for tx in parents if tx.txid_wire() == wire.txid), None)
        if verifier is None or wire.vout >= len(verifier.outputs):
            parser.error("the replay packet lacks the verifier funding output")
        lock = verifier.outputs[wire.vout].script
        if sha256(lock).hexdigest() != args.replay_verifier_sha256:
            parser.error("the verifier funding lock differs from the approved digest")
        for receipt in replay(archive, lock):
            print(receipt.transaction.txid(), receipt.confirmations)
        return
    if args.proof is None:
        parser.error("supply a Groth16 proof artifact")
    artifact = json.loads(args.proof.read_text())
    key, public, proof = load_artifacts(artifact, artifact, artifact["public_signals"])
    if args.replay is not None:
        with lzma.open(args.replay, "rt", encoding="utf-8") as stream:
            receipts = replay(json.load(stream), verifier_script(key, public))
        for receipt in receipts:
            print(receipt.transaction.txid(), receipt.confirmations)
        return
    if not (args.node_url and args.cookie and args.out):
        parser.error("a new trial requires --node-url, --cookie and --out")
    summary, archive = run(Regtest(args.node_url, args.cookie), key, public, proof,
                           literal_funding=args.literal_funding)
    save(args.out, summary)
    if args.archive is not None:
        if args.archive.suffix == ".xz":
            with lzma.open(args.archive, "xt", encoding="utf-8") as stream:
                print(json.dumps(archive), file=stream)
        else:
            save(args.archive, archive)


if __name__ == "__main__":
    main()
