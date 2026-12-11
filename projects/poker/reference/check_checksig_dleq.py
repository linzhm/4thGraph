"""Offline CHECKSIG DLEQ experiment, using fresh auxiliary witnesses per case.

This tests an isolated proof output. It does not construct a poker transaction or
establish any game, card, payment, or same-parent transaction binding.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from time import perf_counter

from fourthgraph.bsv.script import push, script_operations
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA
from fourthgraph.bsv.transaction import Input, Output, Transaction, hash256, preimage_all

from check_checksig_multiply import FIELD, G, ORDER, add, multiply, packet
from check_reveal_script import affine, bindings, witness
from check_signed_private_spends import SEATS, compile_forth, run_plan, source, test_key
from setup_race import p2pkh


PROJECT = Path(__file__).resolve().parents[1]


def challenge(context, key, c1, blob):
    value = sha256(context).digest()
    fields = ((b"pk", key), (b"share", blob[:33]), (b"c1", c1),
              (b"t_g", blob[33:66]), (b"t_c1", blob[66:99]))
    for name, data in fields:
        value = sha256(value + len(name).to_bytes(8, "big") + name
                       + len(data).to_bytes(8, "big") + data).digest()
    domain = b"ziffle/DLEQ/v1"
    dst = domain + bytes([len(domain)])
    b0 = sha256(bytes(48) + value + bytes.fromhex("003000") + dst).digest()
    b1 = sha256(b0 + b"\x01" + dst).digest()
    b2 = sha256(bytes(a ^ b for a, b in zip(b0, b1)) + b"\x02" + dst).digest()
    return int.from_bytes(b1 + b2[:16], "big") % ORDER


def arkworks_point(point):
    x, y = point
    return x.to_bytes(32, "little") + bytes([128 if y > FIELD // 2 else 0])


def synthetic_proof(params, *, bad_first=False, bad_second=False):
    """Build a statement where either equation alone can be made false."""
    secret, nonce = 19, 23
    key = multiply(secret)
    cipher = affine(params["reveal-c1"])
    token = multiply(secret, cipher)
    first = add(multiply(nonce), G) if bad_first else multiply(nonce)
    second = add(multiply(nonce, cipher), G) if bad_second else multiply(nonce, cipher)
    public_key = arkworks_point(key)
    updated = dict(params, **{"reveal-key": public_key,
                              "reveal-key-x": key[0].to_bytes(32, "big"),
                              "reveal-key-y": key[1].to_bytes(32, "big")})
    prefix = arkworks_point(token) + arkworks_point(first) + arkworks_point(second)
    e = challenge(updated["reveal-context"], public_key, updated["reveal-c1"], prefix)
    response = (nonce - e * secret) % ORDER
    blob = prefix + response.to_bytes(32, "little")
    blob += b"".join(point[1].to_bytes(32, "little") for point in (token, first, second))
    return updated, blob


def negate_commitment(blob):
    first = affine(blob[33:66])
    negated = first[0], (-first[1]) % FIELD
    return blob[:33] + arkworks_point(negated) + blob[66:163] + negated[1].to_bytes(32, "little") + blob[195:]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planner", type=Path, help="path to poker-settlement-fixture")
    parser.add_argument("--4thg", default="4thg", dest="cli")
    parser.add_argument("--deferred", action="store_true", help="test the shorter deferred-check candidate")
    args = parser.parse_args()

    anchor = source("public reveal transcript fixture", 6000, b"\x51")
    vector = run_plan(args.planner.resolve(), {
        "fund_txid": anchor.txid(),
        "reveal_vectors": True,
        "payout_scripts": [p2pkh(test_key(10 + seat)).hex() for seat in range(SEATS)],
    })
    sample, independent, wrong_slot = vector["samples"]
    params = bindings(vector, sample)
    original = witness(sample["shares"][0])
    z = int.from_bytes(original[99:131], "little")
    changed_z = original[:99] + ((z + 1) % ORDER).to_bytes(32, "little") + original[131:]
    zero_z = original[:99] + bytes(32) + original[131:]
    noncanonical_z = original[:99] + ORDER.to_bytes(32, "little") + original[131:]
    invalid_token_flag = original[:32] + bytes([original[32] | 0x40]) + original[33:]
    invalid_commitment_y = original[:163] + FIELD.to_bytes(32, "little") + original[195:]

    synthetic_params, synthetic = synthetic_proof(params)
    first_params, bad_first = synthetic_proof(params, bad_first=True)
    second_params, bad_second = synthetic_proof(params, bad_second=True)
    cases = (
        ("valid", params, original, True, None),
        ("independent_valid", params, witness(independent["shares"][0]), True, None),
        ("synthetic_valid", synthetic_params, synthetic, True, None),
        ("changed_output_fresh_preimage", params, original, True, None),
        ("changed_output_wrong_preimage", params, original, False, "wrong_preimage"),
        ("wrong_first_equation", first_params, bad_first, False, "first"),
        ("wrong_second_equation", second_params, bad_second, False, "second"),
        ("wrong_slot_fresh_witness", bindings(vector, sample, slot_override=14), original, False, None),
        ("wrong_slot_proof_fresh_witness", params, witness(wrong_slot["shares"][0]), False, None),
        ("other_seat_fresh_witness", params, witness(sample["shares"][1]), False, None),
        ("tampered_response_fresh_witness", params, changed_z, False, None),
        ("zero_response_fresh_witness", params, zero_z, False, None),
        ("noncanonical_response", params, noncanonical_z, False, None),
        ("negated_commitment_fresh_witness", params, negate_commitment(original), False, None),
        ("invalid_token_encoding", params, invalid_token_flag, False, "encoding"),
        ("commitment_y_out_of_range", params, invalid_commitment_y, False, "encoding"),
    )

    print("case,lock_bytes,unlock_bytes,accepted,elapsed_ms", flush=True)
    static_checksig_ops = None
    for name, case_params, blob, expected, isolated in cases:
        filename = "reveal-checksig-deferred.fth" if args.deferred else "reveal-checksig.fth"
        lock = compile_forth(args.cli, PROJECT / "forth" / filename, "reveal-native-dleq-lock",
                             case_params, optimize=True)
        operations = list(script_operations(lock))
        suffix = b"".join(operations[operations.index(b"\xab") + 1:])
        static_checksig_ops = sum(op in (b"\xac", b"\xad") for op in operations)
        parent = source("dleq checksig " + name, 1000, lock)
        amount = 998 if name.startswith("changed_output_") else 999
        spend = Transaction((Input(parent.txid_wire(), 0),), (Output(amount, b"\x51"),))
        preimage_spend = spend
        if isolated == "wrong_preimage":
            preimage_spend = Transaction((Input(parent.txid_wire(), 0),), (Output(999, b"\x51"),))
        preimage = preimage_all(preimage_spend, 0, 1000, suffix)
        digest = int.from_bytes(hash256(preimage), "big") % ORDER

        key, c1 = case_params["reveal-key"], case_params["reveal-c1"]
        # Build all auxiliary records from the mutated relation whenever it is
        # representable. The encoding cases deliberately lack a valid affine
        # representation, so use the canonical original points for those cases.
        coordinates = original if isolated == "encoding" else blob
        e = challenge(case_params["reveal-context"], key, c1, blob)
        response = int.from_bytes(blob[99:131], "little")
        # For the noncanonical response, the scalar is out of range and cannot
        # have a matching valid packet. The other arithmetic uses its residue.
        packet_response = response % ORDER
        public_key, cipher, token = affine(key), affine(c1), affine(coordinates[:33])
        first, second = affine(coordinates[33:66]), affine(coordinates[66:99])
        first_holds = add(multiply(e, public_key), multiply(packet_response)) == first
        second_holds = add(multiply(packet_response, cipher), multiply(e, token)) == second
        if expected:
            assert first_holds and second_holds, name
        if isolated == "first":
            assert not first_holds and second_holds, name
        if isolated == "second":
            assert first_holds and not second_holds, name
        records = (
            packet(public_key, first, e, packet_response, digest),
            packet(cipher, multiply(packet_response, cipher), packet_response, 0, digest),
            packet(token, multiply(e, token), e, 0, digest),
        )
        unlocking = push(preimage) + push(blob) + b"".join(push(record) for record in records)
        signed = spend.with_script(0, unlocking)
        request = {
            "schema": REQUEST_SCHEMA,
            "transaction_hex": signed.serialize().hex(),
            "parents": [parent.serialize().hex()],
            "utxo_heights": [1000],
            "spend_height": 1001,
            "activation_height": 2,
        }
        start = perf_counter()
        run = subprocess.run([args.cli, "validate-spend", "-"], input=json.dumps(request),
                             text=True, capture_output=True)
        elapsed = 1000 * (perf_counter() - start)
        assert run.returncode in (0, 3), (name, run.returncode, run.stdout, run.stderr)
        accepted = json.loads(run.stdout)["status"] == "accepted"
        print(f"{name},{len(lock)},{len(unlocking)},{str(accepted).lower()},{elapsed:.2f}", flush=True)
        assert accepted == expected, (name, run.stdout)
    print(f"static_checksig_ops={static_checksig_ops}")


if __name__ == "__main__":
    main()
