"""Replay both same-policy successors of an isolated Demo-70 payment."""

from dataclasses import replace
from hashlib import sha256

from ecdsa.util import sigencode_der_canonize
from fourthgraph.bsv.native_payments import p2pk_lock
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction, hash256, preimage_all

from lifecycle_profile import digest, fixture_key, require


VERSION = "demo-70-continuing-transfer-candidate-v1"
FEE = 100
CHANGE_SATS = 1200
STATE_BYTES = 34
SEPARATOR = asm("OP_CODESEPARATOR")


def check_token_successors(policy, compile_code, replay):
    require(policy["max_units"] == 70, "continuing lock is scoped to the frozen Demo-70 supply")
    candidate = {"id": VERSION, "deployment": "synthetic-offline", "base_policy_sha256": digest(policy),
                 "asset": policy["asset_id"], "max_units": 70, "fee_satoshis": FEE, "change_satoshis": CHANGE_SATS}
    identity = bytes.fromhex(digest(candidate))

    def build_code(name, policy_digest):
        build = compile_code(name, policy_digest)
        code_bytes = bytes.fromhex(build["artifact"]["script_hex"])
        require(build["status"] == "passed" and build["artifact"]["script_sha256"] == sha256(code_bytes).hexdigest(),
                "build returned a different continuing Script")
        return code_bytes

    code = build_code("token-successors-build", identity)
    code_hash = sha256(code).hexdigest()
    other_identity = bytes.fromhex(digest({**candidate, "id": "independent-test-policy"}))
    other_code = build_code("token-successors-other-policy-build", other_identity)
    require(code != other_code, "different policy must produce different Script bytes")

    keys = {role: fixture_key(role) for role in ("r1", "r2", "carol", "dave")}
    public = {role: key.verifying_key.to_string("compressed") for role, key in keys.items()}

    def state(owner, units):
        return public[owner] + bytes([units])

    def token_output(token_state, satoshis):
        return Output(satoshis, push(token_state) + SEPARATOR + code)

    def output_state(output):
        size = 1 + STATE_BYTES
        require(output.script[:1] == bytes([STATE_BYTES]) and output.script[size:] == SEPARATOR + code,
                "accepted output differs from the continuing policy")
        return output.script[1:size]

    root = Transaction((Input(sha256(identity).digest(), 0),), (token_output(state("r1", 40), 2500),))
    results = {}

    def spend(name, parent, vout, owner, receiver, units, height, *,
              wrong_output_lock=None, wrong_change_units=False, wrong_signer=None):
        previous = parent.outputs[vout]
        current = output_state(previous)
        require(current[:33] == public[owner], "fixture owner differs from the actual input state")
        recipient = state(receiver, units)
        change = current[-1] - units
        recipient_sats = previous.value - FEE - (CHANGE_SATS if change else 0)
        outputs = [token_output(recipient, recipient_sats)]
        if change:
            outputs.append(token_output(state(owner, change + int(wrong_change_units)), CHANGE_SATS))
        if wrong_output_lock is not None:
            output_index, replacement = wrong_output_lock
            outputs[output_index] = replace(outputs[output_index], script=replacement)

        tx = Transaction((Input(parent.txid_wire(), vout),), tuple(outputs))
        preimage = preimage_all(tx, 0, previous.value, code)
        signature = keys[wrong_signer or owner].sign_digest_deterministic(
            hash256(preimage), hashfunc=sha256, sigencode=sigencode_der_canonize)
        witness = push(signature + b"\x41") + push(identity) + push(recipient) + push(preimage)
        signed = tx.with_script(0, witness)
        rejected = wrong_output_lock is not None or wrong_change_units or wrong_signer is not None
        receipt = replay(f"continuing-{name}", signed, [(parent, vout, height - 1)], height, rejected=rejected)
        row = {
            "spend_receipt": receipt, "script": "rejected" if rejected else "accepted",
            "prevout": Outpoint(parent.txid_wire(), vout).text(), "input_units": current[-1],
            "previous_satoshis": previous.value, "spend_height": height, "utxo_height": height - 1,
            "txid": signed.txid(), "wire_sha256": sha256(signed.serialize()).hexdigest(),
            "wire_bytes": len(signed.serialize()), "unlock_bytes": len(witness),
            "executing_preimage_sha256d": hash256(preimage).hex(),
            "ordered_outputs_sha256d": hash256(b"".join(output.serialize() for output in outputs)).hex(),
        }
        if not rejected:
            row["outputs"] = [
                {"outpoint": Outpoint(signed.txid_wire(), index).text(), "units": output_state(output)[-1],
                 "owner_key": output_state(output)[:33].hex(), "satoshis": output.value,
                 "script_sha256": sha256(output.script).hexdigest(), "script_code_sha256": code_hash}
                for index, output in enumerate(signed.outputs)
            ]
        results[name] = row
        return signed

    payment = spend("payment", root, 0, "r1", "r2", 39, 4)
    spend("recipient-respend", payment, 0, "r2", "carol", 39, 5)
    spend("change-respend", payment, 1, "r1", "dave", 1, 5)
    spend("recipient-other-policy", root, 0, "r1", "r2", 39, 4,
          wrong_output_lock=(0, push(state("r2", 39)) + SEPARATOR + other_code))
    spend("change-old-lock", root, 0, "r1", "r2", 39, 4, wrong_output_lock=(1, p2pk_lock(public["r1"])))
    spend("change-units-mismatch", root, 0, "r1", "r2", 39, 4, wrong_change_units=True)
    spend("change-wrong-holder", payment, 1, "r1", "dave", 1, 5, wrong_signer="r2")

    terminal = [results[name]["outputs"][0] for name in ("recipient-respend", "change-respend")]
    require([row["units"] for row in terminal] == [39, 1], "successor flow lost its fixture supply")
    return {
        "schema": "4thgraph.spv-token.continuing-transfer-evidence/1",
        "scope": "full-input Script replay of a synthetic same-policy transfer and both re-spends",
        "status": "passed", "candidate": candidate, "candidate_sha256": identity.hex(),
        "detached_receipt_profile": policy["proof"]["profile"],
        "script_build": "token-successors-build.json", "script_code_sha256": code_hash,
        "other_policy_control": {"candidate_sha256": other_identity.hex(),
                                 "script_build": "token-successors-other-policy-build.json",
                                 "script_code_sha256": sha256(other_code).hexdigest()},
        "script_code_bytes": len(code), "lock_bytes": 1 + STATE_BYTES + len(SEPARATOR) + len(code),
        "cases": results, "terminal_outputs": terminal, "terminal_units": sum(row["units"] for row in terminal),
        "groth16": "not_run", "chain": "not_run",
    }
