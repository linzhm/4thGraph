"""Replay the archived Origin batch lock using its confirmed spend's externally derived sighash.

Negative cases change in-memory descriptor fields or receipt commitments. Only the
archived positive spend is reconstructed as a transaction.
"""

from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Transaction, hash256, preimage_forkid
from fourthgraph.workflow.protocol import BINDING_CODE, FLAG, OUTPUTS_HASH
from tx_engine import Context, Script

from batch_receipts import batch_lock, outpoints
from combined_origin import load_profile
from handoff_output import descriptor
from mimc_effect_compact import effect_script
from regtest_origin import FUND_SATS, receipt
from script_verifier import REF, require
from verifier_size_audit import PIN, optimized_predicate


HERE = Path(__file__).resolve().parent


def passes(lock, witness, digest):
    vm = Context(script=Script(witness), lock_script=Script(lock), tx_version=2, z=digest)
    return vm.evaluate(quiet=True) and vm.get_stack().size() == 1 and vm.get_altstack().size() == 0


def main():
    require(chain_metadata()["commit"] == CONTEXT_PIN, "unexpected Script interpreter")
    evidence = json.loads((HERE / "batch-optimized-final.json").read_text())
    producer, fields = descriptor(0)
    points = outpoints(fields[-1])
    states = fields[6:8]
    owners = tuple(bytes.fromhex(row["recipient_script"]) for row in evidence["receipts_live_at_observed_tip"])
    pred, proof, conserve = load_profile(HERE / "results", PIN, optimized_predicate)
    lock = batch_lock(points[0], owners, pred, conserve, effect_script(reduce_every=2))
    require(sha256(lock).hexdigest() == evidence["lock_sha256"], "different approval lock")
    outputs = tuple(receipt(point, state, owner) for point, state, owner in zip(points, states, owners, strict=True))
    funding_txid = evidence["funding"]["txid"]
    batch = Transaction((Input(bytes.fromhex(funding_txid)[::-1], 0),), outputs)
    preimage = preimage_forkid(batch, 0, 2*FUND_SATS, BINDING_CODE, FLAG)
    digest = hash256(preimage)

    def witness(desc, p):
        return proof + b"".join(push(field) for field in (*desc[:-1], p))

    positive = witness(fields, preimage)
    signed = batch.with_script(0, positive)
    require(signed.txid() == evidence["prepare_batch"]["txid"], "different archived spend")
    require(len(signed.serialize()) == evidence["prepare_batch"]["bytes"], "different wire size")
    require(passes(lock, positive, digest), "full positive failed")
    require(not passes(lock, positive, bytes(32)), "terminal CHECKSIG ignored supplied digest")

    raw_parents = json.loads(REF.read_text())["transactions"]
    parents = [Transaction.parse(bytes.fromhex(raw_parents[name])) for name in ("merge", "next")]
    validate_at_heights(producer, parents, spend_height=4, activation_height=2, utxo_heights=(3, 3))

    def flip_first(datum):
        return bytes([datum[0] ^ 1]) + datum[1:]

    def replace_field(index, replacement):
        return (*fields[:index], replacement, *fields[index+1:])

    # Each wrong descriptor is considered with the real positive transaction context.
    bad_openings = {
        "opaque_producer_unlock_changed": replace_field(1, flip_first(fields[1])),
        "first_parent_outpoint_changed": replace_field(0, flip_first(fields[0])),
        "current_producer_output_states_swapped": (*fields[:6], states[1], states[0], fields[-1]),
        "first_authenticated_input_owner_changed": replace_field(4, fields[4][:21] + flip_first(fields[4][21:])),
    }
    for name, altered in bad_openings.items():
        require(not passes(lock, witness(altered, preimage), digest), name)

    # These are proposed TxOut records only. Pair each hypothetical outputs hash
    # with the matching digest so refusal does not hinge on a stale sighash.
    bad_outputs = {
        "same_producer_wrong_vout_for_first_receipt": (receipt(points[1], states[0], owners[0]), outputs[1]),
        "different_producer_same_vout": (receipt(flip_first(points[0]), states[0], owners[0]), outputs[1]),
        "correct_outpoint_wrong_sibling_state": (receipt(points[0], states[1], owners[0]), outputs[1]),
        "correct_outpoint_changed_recipient": (receipt(points[0], states[0], owners[1]), outputs[1]),
        "reordered_authorized_receipts": outputs[::-1],
        "omitted_second_receipt": outputs[:1],
    }
    for name, records in bad_outputs.items():
        replacement_hash = hash256(b"".join(item.serialize() for item in records))
        p = preimage[:OUTPUTS_HASH] + replacement_hash + preimage[OUTPUTS_HASH+32:]
        require(not passes(lock, witness(fields, p), hash256(p)), name)

    return {
        "chain_gang": CONTEXT_PIN,
        "origin_vk_sha256": PIN,
        "origin_proof_sha256": sha256((HERE / "results/origin.proof").read_bytes()).hexdigest(),
        "approval_lock_sha256": sha256(lock).hexdigest(),
        "approval_lock_bytes": len(lock),
        "approval_input": f"{funding_txid}:0",
        "confirmed_batch_txid_matched": signed.txid(),
        "confirmed_batch_bytes": len(signed.serialize()),
        "witness_bytes": len(positive),
        "complete_vm_pass_with_archived_transaction_digest": True,
        "terminal_checksig_rejected_wrong_vm_digest": True,
        "historical_producer": producer.txid(),
        "historical_outputs": [
            {"vout": index, "units": int.from_bytes(state[8:16], "little")}
            for index, state in enumerate(states)
        ],
        "independent_historical_producer_replay": "both inputs validated against archived parents at synthetic heights",
        "descriptor_rejections": list(bad_openings),
        "receipt_record_rejections": list(bad_outputs),
        "boundary": "The trusted approval lock pins the historical producer and receipt labels. Its Script hashes the producer unlocks as bytes. It does not execute those historic unlocks, prove header inclusion, or consume either historical outpoint. The batch spends its approval input.",
    }


if __name__ == "__main__":
    print(json.dumps(main(), indent=2))
