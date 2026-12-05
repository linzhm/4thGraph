"""Prove two consecutive issued transfers with the same companion verifier."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from time import perf_counter

from build_demo70_same_spend import (
    ACCEPTANCE, FIELDS, LINKER, checksum, command, compile_and_setup, limb_values, link_lock, read, require, write,
)

CIRCUIT = "demo70_continuing_proof"
VERIFIER_SATS = 1000


def run(args):
    from ecdsa.util import sigencode_der_canonize
    from fourthgraph.bsv.pushtx import PUBLIC
    from fourthgraph.bsv.script import asm, push, script_operations
    from fourthgraph.bsv.spend_validation import validate_spend
    from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction, blob, hash256, preimage_all
    from fourthgraph.verification.bls12381.verifier import public_signals
    from demo70_issued_fixture import compile_lock, construct_issuance, issuer_profile
    from lifecycle_profile import digest, fixture_key

    out = args.output
    out.mkdir()
    os.environ["PYTHONPATH"] = str(args.toolchain / "src")
    profile = {
        **issuer_profile(read(ACCEPTANCE / "lifecycle-profile.json")),
        "id": "demo-70-issued-continuing-proof-v1",
        "continuation": "same_token_and_required_proof_companion_v1",
        "proof_funding_role": "proof-funding", "proof_funding_satoshis": VERIFIER_SATS,
    }
    identity = bytes.fromhex(digest(profile))
    sponsor = fixture_key(profile["proof_funding_role"])
    sponsor_pubkey = sponsor.verifying_key.to_string("compressed")
    suffix = push(sponsor_pubkey) + asm("OP_CHECKSIGVERIFY") + push(PUBLIC) + asm("OP_CHECKSIG")
    draft_template = Transaction((Input(bytes(32), 0), Input(bytes(32), 0)), ())
    template = bytearray(preimage_all(draft_template, 1, VERIFIER_SATS, suffix))
    require(len(template) == 227, "unexpected compact preimage width")
    template[4:36] = bytes(32)
    template[187:219] = bytes(32)  # No verifier-key dependent output bytes enter the R1CS.
    zkey, vk, dimensions, params = compile_and_setup(args, out, template, identity, circuit=CIRCUIT)
    verifier, linker = link_lock(args.toolchain, out, vk, suffix, {
        "policy-packet": b"".join(value.to_bytes(16, "little") for value in limb_values(identity)),
        "holder-key": sponsor_pubkey, "binding-key": PUBLIC,
    }, source="token-proof-companion.fth", entry="continuing-proof-companion")
    script_code_offset = len(verifier) - len(suffix)
    require(tuple(script_operations(verifier[:script_code_offset]))[-1] == asm("OP_CODESEPARATOR"),
            "companion lacks its compact signing anchor")
    verifier_field_hash = sha256(blob(verifier)).digest()
    token = compile_lock(args.toolchain, out, "continuing-token-build", "token-proof-successors.fth",
                         "continuing-proof-token",
                         {"policy-digest": identity, "verifier-script-field-sha256": verifier_field_hash})
    separator = asm("OP_CODESEPARATOR")

    def state(holder, units):
        return fixture_key(holder).verifying_key.to_string("compressed") + bytes([units])

    def token_output(holder, units, sats):
        return Output(sats, push(state(holder, units)) + separator + token)

    mint_lock = token_output(profile["mint_holder"], profile["issued_units"], profile["previous_satoshis"]).script
    bootstrap, mint, cases = construct_issuance(args.toolchain, out, profile, identity, mint_lock)
    calculator = out / f"{CIRCUIT}_js/generate_witness.js"
    wasm = calculator.parent / f"{CIRCUIT}.wasm"

    def sign(key, preimage):
        return key.sign_digest_deterministic(hash256(preimage), hashfunc=sha256,
                                             sigencode=sigencode_der_canonize) + b"\x41"

    def build_transfer(parent, holder, receiver, input_units, units, seed):
        previous = parent.outputs[0]
        require(previous == token_output(holder, input_units, previous.value), "incorrect current token state")
        # A new synthetic verifier funding output for each ordinary fixture spend.
        funding = Transaction((Input(sha256(identity + bytes([seed])).digest(), 0),),
                              (Output(VERIFIER_SATS, verifier),))
        change = input_units - units
        outputs = [token_output(receiver, units, previous.value - 100 - (1200 if change else 0))]
        if change:
            outputs.append(token_output(holder, change, 1200))
        draft = Transaction((Input(parent.txid_wire(), 0), Input(funding.txid_wire(), 0)), tuple(outputs))
        prevouts = b"".join(i.outpoint() for i in draft.inputs)
        token_view = preimage_all(draft, 0, previous.value, token)
        proof_view = preimage_all(draft, 1, VERIFIER_SATS, suffix)
        token_witness = b"".join(map(push, (sign(fixture_key(holder), token_view), identity, state(receiver, units),
                                           funding.serialize(), prevouts, token_view)))
        proof_witness_prefix = push(sign(sponsor, proof_view)) + push(proof_view)
        return draft, funding, prevouts, token_view, proof_view, token_witness, proof_witness_prefix

    def make_proof(name, view, prevouts):
        public = [str(value) for value in limb_values(identity + hash256(view))]
        data = {**dict(zip(FIELDS, public, strict=True)), "preimage": list(view), "ordered_prevouts": list(prevouts)}
        witness, wtns = out / f"{name}.witness.json", out / f"{name}.wtns"
        proof, signals = out / f"{name}.proof.json", out / f"{name}.public.json"
        write(witness, data)
        start = perf_counter()
        command("node", calculator, wasm, witness, wtns, cwd=out)
        command(args.snarkjs, "groth16", "prove", zkey, wtns, proof, signals, cwd=out)
        elapsed = perf_counter() - start
        require(read(signals) == public, "independent preimage differs from circuit public values")
        require("OK!" in command(args.snarkjs, "groth16", "verify", vk, signals, proof, cwd=out),
                "independent Groth16 verifier rejected")
        packet, _ = script_operations(linker.verifier.witness(
            public_signals(signals.read_bytes()), proof.read_text(), sources=linker.inputs))
        return packet, checksum(proof), elapsed

    def replay(name, parent, material, height, packet, *, expected="accepted"):
        draft, funding, _, token_view, proof_view, token_witness, proof_witness_prefix = material
        verifier_witness = proof_witness_prefix + packet if packet else b""
        signed = draft.with_script(0, token_witness).with_script(1, verifier_witness)
        require(preimage_all(signed, 0, parent.outputs[0].value, token) == token_view
                and preimage_all(signed, 1, VERIFIER_SATS, suffix) == proof_view,
                "filling witnesses changed an executing view")
        request = {"schema": "4thgraph.spend-request/1", "transaction_hex": signed.serialize().hex(),
                   "parents": [parent.serialize().hex(), funding.serialize().hex()], "spend_height": height,
                   "activation_height": 2, "utxo_heights": [height - 1, 3]}
        result = validate_spend(request)
        write(out / f"{name}.input.json", request)
        write(out / f"{name}.script.json", result)
        require(result["status"] == expected and result["txid"] == signed.txid(), f"{name}: {result}")
        cases[name] = {"spend_request": f"{name}.input.json", "script": expected, "txid": signed.txid(),
                       "prevout": Outpoint(parent.txid_wire(), 0).text(),
                       "verifier_prevout": Outpoint(funding.txid_wire(), 0).text(),
                       "wire_sha256": sha256(signed.serialize()).hexdigest(), "wire_bytes": len(signed.serialize()),
                       "token_view_sha256d": hash256(token_view).hex(), "proof_view_sha256d": hash256(proof_view).hex(),
                       "successor_outpoints": [Outpoint(signed.txid_wire(), i).text() for i in range(len(signed.outputs))]}
        return signed

    first_material = build_transfer(mint, profile["mint_holder"], profile["recipient"], 30, 18, 1)
    proof_a, hash_a, elapsed_a = make_proof("first-payment", first_material[4], first_material[2])
    first = replay("first-payment", mint, first_material, 6, proof_a)
    second_material = build_transfer(first, profile["recipient"], "dave", 18, 18, 2)
    proof_b, hash_b, elapsed_b = make_proof("second-payment", second_material[4], second_material[2])
    second = replay("second-payment", first, second_material, 7, proof_b)
    cases["first-payment"].update(proof_sha256=hash_a, witness_and_prove_seconds=elapsed_a)
    cases["second-payment"].update(proof_sha256=hash_b, witness_and_prove_seconds=elapsed_b)
    replay("second-missing-proof", first, second_material, 7, b"", expected="rejected")
    replay("second-mismatched-proof", first, second_material, 7, proof_a, expected="rejected")
    require("Invalid proof" in command(args.snarkjs, "groth16", "verify", vk, out / "second-payment.public.json",
                                       out / "first-payment.proof.json", cwd=out, expected=1),
            "unexpected mismatch verdict")

    approved = Outpoint(bootstrap.txid_wire(), 0).text()
    previous = approved
    prior_wire = bootstrap.serialize().hex()
    ordered = ("genesis-right", "authorized-mint", "first-payment", "second-payment")
    for name in ordered:
        request = read(out / cases[name]["spend_request"])
        pay = Transaction.parse(bytes.fromhex(request["transaction_hex"]))
        require(request["parents"][0] == prior_wire and
                Outpoint(pay.inputs[0].txid, pay.inputs[0].vout).text() == previous,
                f"{name}: receipt does not start from the selected lineage")
        require(validate_spend(request)["status"] == "accepted", f"{name}: receiver replay rejected")
        previous, prior_wire = Outpoint(pay.txid_wire(), 0).text(), pay.serialize().hex()
    require(second.outputs == (token_output("dave", 18, 1600),), "terminal recipient state differs")

    report = {
        "schema": "4thgraph.spv-token.issued-proof-continuation/1", "scope": "isolated proof-required continuation test",
        "profile": profile, "profile_sha256": identity.hex(), "toolchain_revision": LINKER,
        "approved_anchor": approved, "lineage_replay": list(ordered), "public_fields": FIELDS,
        "circuit": dimensions, "parameters": params, "token_code_sha256": sha256(token).hexdigest(),
        "token_code_bytes": len(token), "verifier_sha256": sha256(verifier).hexdigest(),
        "verifier_bytes": len(verifier), "verifier_script_field_sha256": verifier_field_hash.hex(),
        "terminal": [{"outpoint": previous, "units": 18},
                     {"outpoint": Outpoint(first.txid_wire(), 1).text(), "units": 12}],
        "terminal_requires_proof_companion": True, "chain_inclusion": "not_run",
        "recursive_predecessor_proof": "not_run", "cases": cases,
    }
    write(out / "continuing-proof-report.json", report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("output", "toolchain", "circom", "snarkjs", "ptau"):
        parser.add_argument("--" + name, type=lambda p: Path(p).resolve(), required=True)
    parser.add_argument("--ptau-sha256", required=True)
    args = parser.parse_args()
    try:
        require(command("git", "rev-parse", "HEAD", cwd=args.toolchain).strip() == LINKER
                and not command("git", "status", "--porcelain", cwd=args.toolchain).strip(),
                "use the clean pinned #240 linker checkout")
        sys.path[:0] = [str(args.toolchain / "src"), str(ACCEPTANCE)]
        run(args)
    except (KeyError, OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"continuation test failed: {error}\n")
    print(args.output / "continuing-proof-report.json")


if __name__ == "__main__":
    main()
