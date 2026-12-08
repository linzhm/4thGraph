"""Sign isolated Lease fixtures and check actual scripts with chain-gang."""

import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils

REFERENCE = Path(__file__).resolve().parents[2]
REPOSITORY = Path(__file__).resolve().parents[5]
sys.path[:0] = [str(REFERENCE), str(REPOSITORY / "src")]
from namespace_project.lease import LeaseState, SIGHASH_ALL, compile_lease
from namespace_project._fixture import SECP256K1_ORDER, _key, lease_witness


def sign_digest(key, digest, *, sighash=SIGHASH_ALL):
    encoded = key.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256()), deterministic_signing=True))
    r, s = utils.decode_dss_signature(encoded)
    return utils.encode_dss_signature(r, min(s, SECP256K1_ORDER - s)) + bytes([sighash])


def sign_transition(template, action, candidate, prior, fund, owner, payer, state, *, change=None):
    tx = template.tx
    owner_key, owner_pub, _ = owner
    actual = candidate.inputs[1]
    if actual.txid != fund.txid_wire():
        raise ValueError("wrong external funding parent")
    funding_output = fund.outputs[actual.vout]
    image0 = tx.preimage_forkid(candidate, 0, template.amount, template.code, SIGHASH_ALL)
    image1 = tx.preimage_forkid(candidate, 1, funding_output.value, funding_output.script, SIGHASH_ALL)
    witness = lease_witness(template, candidate, prior, action, state, sign_digest(owner_key, tx.hash256(image0)),
                               owner_pub, change=change)
    pay_witness = template.script.push(sign_digest(payer[0], tx.hash256(image1)))
    return candidate.with_script(0, witness).with_script(1, pay_witness)


def replay():
    p = compile_lease()
    from fourthgraph.bsv.spend_validation import validate_spend

    tx = p.tx
    owner, buyer, payer = (_key(index) for index in (21, 22, 23))
    round_id = sha256(b"YNS isolated control fixture").digest()
    initial = LeaseState(round_id, owner[2], sha256(b"initial Zone").digest(), 210)
    updated = replace(initial, zone=sha256(b"replacement Zone").digest())
    transferred = replace(updated, owner=buyer[2])
    renewed = replace(transferred, expiry=transferred.expiry + p.renewal_period)
    start = tx.Transaction((tx.Input(b"\x10" * 32, 0),), (p.output(initial),))
    fund = tx.Transaction((tx.Input(b"\x20" * 32, 0),),
                          tuple(tx.Output(20_000, p.payments.p2pk_lock(payer[1])) for _ in range(3)))
    results = []

    def check(name, actual, previous, *, expected, height):
        request = {
            "schema": "4thgraph.spend-request/1", "transaction_hex": actual.serialize().hex(),
            "parents": [previous.serialize().hex(), fund.serialize().hex()],
            "utxo_heights": [height - 1, 100], "activation_height": 2, "spend_height": height,
        }
        outcome = validate_spend(request)
        if outcome["status"] != expected:
            raise ValueError(f"{name}: expected {expected}, got {outcome}")
        results.append({"case": name, "status": outcome["status"], "height": height,
                        "wire_bytes": len(actual.serialize()), "transaction_hex": request["transaction_hex"]})

    def signed(action, previous, state, key, index, *, change=None):
        candidate = p.candidate(action, previous, fund, index, state, change=change)
        return sign_transition(p, action, candidate, previous, fund, key, payer, state, change=change)

    change = (9_000, payer[2])
    update = signed("update", start, updated, owner, 0, change=change)
    check("update", update, start, expected="accepted", height=112)
    transfer = signed("transfer", update, transferred, owner, 1)
    check("transfer", transfer, update, expected="accepted", height=113)
    renew = signed("renew", transfer, renewed, buyer, 2)
    check("renew", renew, transfer, expected="accepted", height=114)
    renew_unsigned = p.candidate("renew", transfer, fund, 2, renewed)
    wrong_payment = replace(renew_unsigned.outputs[1], value=p.renewal_price - 1)
    wrong_next = replace(renew_unsigned.outputs[0], script=p.output(replace(renewed, round_id=b"\x01" * 32)).script)
    for name, outputs, signer in (
        ("previous_owner", renew_unsigned.outputs, owner),
        ("wrong_renewal_payment", (renew_unsigned.outputs[0], wrong_payment), buyer),
        ("wrong_round", (wrong_next, renew_unsigned.outputs[1]), buyer),
        ("extra_successor", (*renew_unsigned.outputs, renew_unsigned.outputs[0]), buyer),
    ):
        changed = replace(renew_unsigned, outputs=outputs)
        actual = sign_transition(p, "renew", changed, transfer, fund, signer, payer, renewed)
        check(name, actual, transfer, expected="rejected", height=114)

    # A valid native spend can arrive late. The YNS rule uses actual confirmed height.
    check("late_renew_native", renew, transfer, expected="accepted", height=initial.expiry)
    try:
        p.check_transition("renew", transferred, renewed, height=initial.expiry)
    except ValueError:
        pass
    else:
        raise ValueError("application accepted a late renewal")
    return {"status": "pass", "lease_code_bytes": len(p.code), "cases": results, "late_renewal_eligible": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        print(json.dumps(replay(), indent=2))
    except (ValueError, OSError) as error:
        parser.exit(1, f"Lease replay: {error}\n")


if __name__ == "__main__":
    main()
