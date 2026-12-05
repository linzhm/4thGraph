"""Exercise a fixed Demo-70 transfer lock on separate synthetic prevouts."""

from dataclasses import replace
from hashlib import sha256

from ecdsa.util import sigencode_der_canonize
from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction, amount, hash256, preimage_all

from lifecycle_profile import accounting, digest, fixture_key, require


VERSION = "demo-70-executing-input-lock-candidate-v1"


def check_token_lock(profile, reference, compile_lock, replay):
    policy, coins = profile["policy"], profile["coins"]
    transfer = next(step for step in profile["steps"] if step["id"] == "transfer")
    flow = accounting(policy, coins, transfer)
    require((flow["input_a"], flow["output_a"], flow["output_b"]) == (40, 39, 1),
            "expected the frozen Demo-70 transfer quantities")
    roles = transfer["vout"]
    outputs = Transaction.parse(bytes.fromhex(reference["transaction_hex"])).outputs
    require([output.value for output in outputs] == [coins[role]["satoshis"] for role in roles],
            "reference payment outputs differ from the Demo-70 manifest")
    holder_role = coins[transfer["vin"][0]]["holder"]
    holder = fixture_key(holder_role)
    other_holder = fixture_key(coins[roles[0]]["holder"])
    holder_pubkey = holder.verifying_key.to_string("compressed")
    previous_sats = 2500  # Covers both fixture outputs and fees without a second input.
    candidate = {
        "id": VERSION, "deployment": "synthetic-offline",
        "base_policy_sha256": digest(policy),
        "input": {"holder": holder_role, "units": flow["input_a"], "satoshis": previous_sats},
        "outputs": [{"role": role, "units": coins[role]["units"], "serialized_output": output.serialize().hex()}
                    for role, output in zip(roles, outputs, strict=True)],
    }
    candidate_digest = bytes.fromhex(digest(candidate))
    output_hash = hash256(b"".join(output.serialize() for output in outputs))
    commitment = hash256(candidate_digest + output_hash)
    build = compile_lock({"transition-commitment": commitment, "owner-key": holder_pubkey,
                          "previous-amount": amount(previous_sats)})
    lock = bytes.fromhex(build["artifact"]["script_hex"])
    lock_digest = sha256(lock).hexdigest()
    require(build["status"] == "passed" and build["artifact"]["script_sha256"] == lock_digest,
            "candidate source build returned a different Script")

    parent = Transaction((Input(b"\x21" * 32, 0),), (Output(previous_sats, lock),))
    sibling = Transaction((Input(b"\x22" * 32, 0),), (Output(previous_sats, lock),))
    wrong_amount = Transaction((Input(b"\x23" * 32, 0),), (Output(previous_sats + 100, lock),))
    wrong_output = (outputs[0], replace(outputs[1], value=outputs[1].value - 1))

    def prepare(funding, successors):
        tx = Transaction((Input(funding.txid_wire(), 0),), successors)
        return tx, preimage_all(tx, 0, funding.outputs[0].value, lock)

    def spend(name, funding, successors, *, claim=candidate_digest, signer=holder, supplied_preimage=None, reject=False):
        tx, preimage = prepare(funding, successors)
        native_signature = signer.sign_digest_deterministic(hash256(preimage), hashfunc=sha256,
                                                             sigencode=sigencode_der_canonize)
        witness_preimage = preimage if supplied_preimage is None else supplied_preimage
        witness = push(native_signature + b"\x41") + push(claim) + push(witness_preimage)
        signed = tx.with_script(0, witness)
        replay_file = replay(f"token-lock-{name}", signed, [(funding, 0, 3)], 4, rejected=reject)
        return {
            "spend_receipt": replay_file,
            "script": "rejected" if reject else "accepted",
            "prevout": Outpoint(funding.txid_wire(), 0).text(),
            "previous_sats": funding.outputs[0].value,
            "actual_script_code_sha256": lock_digest,
            "executing_preimage_sha256d": hash256(preimage).hex(),
            "witness_preimage_sha256d": hash256(witness_preimage).hex(),
            "profile_claim_sha256": claim.hex(),
            "ordered_outputs_sha256d": hash256(b"".join(output.serialize() for output in successors)).hex(),
            "txid": signed.txid(),
            "wire_sha256": sha256(signed.serialize()).hexdigest(),
            "wire_bytes": len(signed.serialize()),
            "unlock_bytes": len(witness),
        }

    _, other_context = prepare(sibling, outputs)
    cases = {
        "approved": spend("approved", parent, outputs),
        "second_outpoint": spend("second-outpoint", sibling, outputs),
        "wrong_profile": spend("wrong-profile", parent, outputs,
                               claim=bytes.fromhex(digest({**candidate, "id": "unrecognized-test-profile"})),
                               reject=True),
        "wrong_output": spend("wrong-output", parent, wrong_output, reject=True),
        "wrong_prevout_context": spend("wrong-prevout-context", parent, outputs,
                                       supplied_preimage=other_context, reject=True),
        "wrong_previous_amount": spend("wrong-previous-amount", wrong_amount, outputs, reject=True),
        "wrong_holder": spend("wrong-holder", parent, outputs, signer=other_holder, reject=True),
    }
    return {
        "schema": "4thgraph.spv-token.executing-input-lock-evidence/1",
        "status": "passed",
        "scope": "complete isolated Script replay for a fixed, synthetic Token transfer",
        "candidate": candidate,
        "candidate_sha256": candidate_digest.hex(),
        "detached_receipt_profile": policy["proof"]["profile"],
        "script_build": "token-lock-build.json",
        "script_sha256": lock_digest,
        "script_bytes": len(lock),
        "holder_key": holder_pubkey.hex(),
        "transition_commitment_sha256d": commitment.hex(),
        "groth16": "not_run",
        "chain": "not_run",
        "cases": cases,
    }
