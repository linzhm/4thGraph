"""Generate and replay a test-only four-limb proof in the executing input."""

import argparse
from dataclasses import replace
from hashlib import file_digest, sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import shutil
from struct import unpack
import subprocess
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[3]
ACCEPTANCE = ROOT / "projects/spv-token/acceptance"
CONTRACTS = ROOT / "projects/spv-token/contracts"
CIRCUIT = "demo70_same_spend"
LINKER = "51645882ee4af490c303a714197d1181af29165b"
SUCCESSOR_PAYMENT = "544d880158e48749137e3392e81d4a55479e673aad68318417fd24798924b9c8"
PROFILE = "demo-70-same-spend-transfer-candidate-v1"
FIELDS = ("policy_hash_hi128", "policy_hash_lo128", "forkid_all_digest_hi128", "forkid_all_digest_lo128")
PREVIOUS_SATS = 2500
CONTEXT = {"spend_height": 4, "activation_height": 2, "utxo_heights": [3]}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def write(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def read(path):
    return json.loads(path.read_bytes())


def checksum(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def command(*args, cwd, expected=0):
    run = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
    require(run.returncode == expected,
            f"{Path(args[0]).name} returned {run.returncode}, expected {expected}: {run.stdout}{run.stderr}")
    return run.stdout + run.stderr


def section(path, file_magic, index, limit):
    with path.open("rb") as stream:
        magic, _, count = unpack("<4sII", stream.read(12))
        require(magic == file_magic and 1 <= count < 100, f"bad {path.name} header")
        for _ in range(count):
            kind, size = unpack("<IQ", stream.read(12))
            if kind == index:
                require(0 < size <= limit, f"bad section size in {path.name}")
                return stream.read(size)
            stream.seek(size, 1)
    raise ValueError(f"missing section in {path.name}")


def r1cs_dimensions(path):
    width, prime, wires, outputs, public, private, _, constraints = unpack(
        "<I32sIIIIQI", section(path, b"r1cs", 1, 256))
    require(width == 32 and int.from_bytes(prime, "little") ==
            0x73eda753299d7d483339d80809a1d80553bda402fffe5bfeffffffff00000001,
            "expected BLS12-381 scalar field")
    exponent = (constraints + public + outputs).bit_length()
    return dict(wires=wires, public_inputs=public, private_inputs=private, constraints=constraints,
                public_outputs=outputs, domain_exponent=exponent, domain_size=1 << exponent)


def limb_values(raw):
    return [int.from_bytes(raw[i:i + 16], "big") for i in range(0, len(raw), 16)]


def compile_and_setup(args, out, preimage_template, policy_digest, *, circuit=CIRCUIT):
    paths = [f"projects/spv-token/circuits/{circuit}.circom",
             "projects/groth16/circuits/sha256_bytes.circom", "projects/groth16/circuits/mimo_relation.circom"]
    for name in paths:
        target = out / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    context = out / f"projects/spv-token/circuits/{circuit}_context.circom"
    context.write_text(
        "pragma circom 2.2.3;\n"
        f"function sameSpendPreimageTemplate() {{ return {list(preimage_template)}; }}\n"
        f"function sameSpendPolicyLimbs() {{ return {limb_values(policy_digest)}; }}\n", encoding="utf-8")
    version = command(args.circom, "--version", cwd=out)
    require("circom compiler 2.2.3" in version, "use pinned Circom 2.2.3")
    log = command(args.circom, paths[0], "--prime", "bls12381", "--r1cs", "--wasm", "--O1", cwd=out)
    (out / "compile.log").write_text(log, encoding="utf-8")
    r1cs = out / f"{circuit}.r1cs"
    dims = r1cs_dimensions(r1cs)
    require(dims["public_inputs"] == 4 and dims["public_outputs"] == 0, "expected four public limbs")
    ptau_pin = checksum(args.ptau)
    require(ptau_pin == args.ptau_sha256, "prepared phase-one file differs from supplied digest")
    zkey = out / f"{circuit}.TEST-ONLY.zkey"
    vk = out / f"{circuit}.TEST-ONLY.vk.json"
    start = perf_counter()
    log = command(args.snarkjs, "groth16", "setup", r1cs, args.ptau, zkey, cwd=out)
    (out / "setup.log").write_text(log, encoding="utf-8")
    command(args.snarkjs, "zkey", "export", "verificationkey", zkey, vk, cwd=out)
    base_width, _, scalar_width, _, wires, public, actual_domain = unpack(
        "<I48sI32sIII", section(zkey, b"zkey", 2, 4096)[:100])
    require((base_width, scalar_width, wires, public, actual_domain) ==
            (48, 32, dims["wires"], 4, dims["domain_size"]), "test key dimensions differ from the R1CS")
    dims.update(r1cs_sha256=checksum(r1cs), context_sha256=checksum(context))
    p = {"approval": "test-only", "prepared_phase_one_sha256": ptau_pin,
         "zkey_sha256": checksum(zkey), "vk_sha256": checksum(vk), "actual_domain_size": actual_domain,
         "setup_seconds": perf_counter() - start}
    return zkey, vk, dims, p


def link_lock(toolchain, out, vk, suffix, bindings, *,
              source="token-same-spend.fth", entry="same-spend-lock"):
    helper = toolchain / "projects/groth16-bls12-381/reference/four_input_v1.py"
    spec = spec_from_file_location("four_input_v1", helper)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    component = out / "verifier-component"
    component.mkdir()
    _, linked, linker = module.link_source(component, vk, checksum(vk))
    options = [part for key, value in bindings.items() for part in ("--bind-bytes", f"{key}={value.hex()}")]
    log = command(sys.executable, "-m", "fourthgraph.cli", "build", CONTRACTS / source,
                  "--kind", "script-builder", "--entry", entry, "--link-groth16",
                  component / "source/link.json", *options, cwd=toolchain)
    result = json.loads(log)
    write(out / "same-spend-lock-build.json", result)
    lock = bytes.fromhex(result["artifact"]["script_hex"])
    require(result["status"] == "passed" and result["details"]["linked_groth16"] == linked,
            "composed lock used a different verifier component")
    require(lock.endswith(b"\xab" + suffix), "composed lock differs from the declared CODESEPARATOR suffix")
    return lock, linker


def run(args):
    from ecdsa.util import sigencode_der_canonize
    from fourthgraph.bsv.pushtx import PUBLIC
    from fourthgraph.bsv.script import asm, push, script_operations
    from fourthgraph.bsv.spend_validation import validate_spend
    from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction, amount, hash256, preimage_all
    from fourthgraph.verification.bls12381.verifier import public_signals
    from lifecycle_profile import digest, fixture_key

    out = args.output
    out.mkdir()
    os.environ["PYTHONPATH"] = str(args.toolchain / "src")
    if args.issued_first_payment:
        from demo70_issued_fixture import construct_issuance, issuer_profile, receive_issued, successors

        profile = issuer_profile(read(ACCEPTANCE / "lifecycle-profile.json"))
        identity = bytes.fromhex(digest(profile))
        outputs = successors(args.toolchain, out, profile, identity)
        previous_sats = profile["previous_satoshis"]
        holder = fixture_key(profile["mint_holder"])
    else:
        request = read(args.successor_report / "demo-continuing-payment.input.json")
        reference = Transaction.parse(bytes.fromhex(request["transaction_hex"]))
        verdict = validate_spend(request)
        require(reference.txid() == SUCCESSOR_PAYMENT and verdict["status"] == "accepted"
                and verdict["txid"] == reference.txid() and len(reference.outputs) == 2,
                "expected the independently checked #243 payment")
        reference_report = read(args.successor_report / "token-lock-successors.json")
        require(reference_report["cases"]["payment"]["txid"] == reference.txid(),
                "successor report and raw payment differ")
        outputs = reference.outputs
        previous_sats = PREVIOUS_SATS
        holder = fixture_key("r1")

    output_hash = hash256(b"".join(o.serialize() for o in outputs))
    holder_pubkey = holder.verifying_key.to_string("compressed")
    suffix = push(holder_pubkey) + asm("OP_CHECKSIGVERIFY") + push(PUBLIC) + asm("OP_CHECKSIG")
    if not args.issued_first_payment:
        profile = {"id": PROFILE, "approval": "test-only", "candidate_input_units": 40,
                   "successor_units": [39, 1], "candidate_holder_key": holder_pubkey.hex(),
                   "base_policy_sha256": reference_report["candidate"]["base_policy_sha256"],
                   "ordered_outputs_sha256d": output_hash.hex(),
                   "successor_policy_sha256": reference_report["candidate_sha256"],
                   "previous_satoshis": previous_sats, "script_code_sha256": sha256(suffix).hexdigest()}
        identity = bytes.fromhex(digest(profile))
    template_tx = Transaction((Input(bytes(32), 0),), outputs)
    template = bytearray(preimage_all(template_tx, 0, previous_sats, suffix))
    require(len(template) == 227, "unexpected ForkID preimage length")
    template[4:36] = bytes(32)
    zkey, vk, dimensions, parameters = compile_and_setup(args, out, template, identity)

    lock, linker = link_lock(args.toolchain, out, vk, suffix, {
        "policy-packet": b"".join(value.to_bytes(16, "little") for value in limb_values(identity)),
        "output-hash": output_hash, "previous-amount": amount(previous_sats),
        "holder-key": holder_pubkey, "binding-key": PUBLIC,
    })
    code_offset = len(lock) - len(suffix)
    require(sum(len(op) for op in script_operations(lock[:code_offset])) == code_offset
            and tuple(script_operations(lock[:code_offset]))[-1] == asm("OP_CODESEPARATOR"),
            "the proof lock lacks the executing signature anchor")
    actual_script_code = lock[code_offset:]
    calculator = out / f"{CIRCUIT}_js/generate_witness.js"
    wasm = calculator.parent / f"{CIRCUIT}.wasm"

    def public_inputs(preimage):
        return [str(value) for value in limb_values(identity + hash256(preimage))]

    def witness(name, preimage, *, expected=0):
        data, wtns = out / f"{name}.witness.json", out / f"{name}.wtns"
        write(data, {**dict(zip(FIELDS, public_inputs(preimage), strict=True)), "preimage": list(preimage)})
        log = command("node", calculator, wasm, data, wtns, cwd=out, expected=expected)
        if expected:
            (out / f"{name}.log").write_text(log, encoding="utf-8")
        return wtns

    def draft(parent, outputs):
        return Transaction((Input(parent.txid_wire(), 0),), outputs)

    def executing_preimage(tx, parent):
        return preimage_all(tx, 0, parent.outputs[0].value, actual_script_code)

    def prove(name, parent, tx):
        preimage = executing_preimage(tx, parent)
        start = perf_counter()
        wtns = witness(name, preimage)
        proof, public = out / f"{name}.proof.json", out / f"{name}.public.json"
        command(args.snarkjs, "groth16", "prove", zkey, wtns, proof, public, cwd=out)
        proof_seconds = perf_counter() - start
        require(read(public) == public_inputs(preimage), "proof differs from independent preimage opening")
        verify_log = command(args.snarkjs, "groth16", "verify", vk, public, proof, cwd=out)
        require("OK!" in verify_log, "independent Groth16 verifier did not accept")
        packet, _ = script_operations(linker.verifier.witness(
            public_signals(public.read_bytes()), proof.read_text(), sources=linker.inputs))
        return packet, proof, public, proof_seconds

    def script_spend(name, parent, tx, packet, proof, public, *, rejected=False, context=CONTEXT):
        preimage = executing_preimage(tx, parent)
        signature = holder.sign_digest_deterministic(hash256(preimage), hashfunc=sha256,
                                                     sigencode=sigencode_der_canonize)
        tx = tx.with_script(0, push(signature + b"\x41") + push(preimage) + packet)
        require(executing_preimage(tx, parent) == preimage, "inserted proof changed the final executing view")
        data = {"schema": "4thgraph.spend-request/1", "transaction_hex": tx.serialize().hex(),
                "parents": [parent.serialize().hex()], **context}
        write(out / f"{name}.input.json", data)
        result = validate_spend(data)
        write(out / f"{name}.script.json", result)
        expected = "rejected" if rejected else "accepted"
        require(result["status"] == expected and result["txid"] == tx.txid(), f"{name}: {result}")
        return dict(spend_request=f"{name}.input.json", script=expected, txid=tx.txid(),
                    prevout=Outpoint(parent.txid_wire(), 0).text(), wire_sha256=sha256(tx.serialize()).hexdigest(),
                    wire_bytes=len(tx.serialize()), unlock_bytes=len(tx.inputs[0].script),
                    public_inputs=public_inputs(preimage), public_file=public.name,
                    proof_sha256=checksum(proof), executing_preimage_sha256d=hash256(preimage).hex(),
                    successor_outpoints=[Outpoint(tx.txid_wire(), i).text() for i in range(len(tx.outputs))])

    cases, controls, issuance = {}, {}, {}
    if args.issued_first_payment:
        bootstrap, parent, issued_cases = construct_issuance(args.toolchain, out, profile, identity, lock)
        tx = draft(parent, outputs)
        name = "first-issued-payment"
        packet, proof, signals, elapsed = prove(name, parent, tx)
        context = {**CONTEXT, "spend_height": 6, "utxo_heights": [5]}
        delivered = script_spend(name, parent, tx, packet, proof, signals, context=context)
        delivered["witness_and_prove_seconds"] = elapsed
        anchor = Outpoint(bootstrap.txid_wire(), 0).text()
        cases = {**issued_cases, name: delivered}
        issuance = receive_issued(out, anchor, outputs)
        controls = {"mint_wrong_signer": cases["mint-wrong-signer"]["script"],
                    "mint_wrong_output": cases["mint-wrong-output"]["script"],
                    "mismatched_mint_parent": issuance["mismatched_mint_parent"]}
    else:
        fixtures = []
        for index, name in enumerate(("first", "second"), 1):
            parent = Transaction((Input(bytes([index]) * 32, 0),), (Output(previous_sats, lock),))
            tx = draft(parent, outputs)
            packet, proof, signals, elapsed = prove(name, parent, tx)
            cases[name] = script_spend(name, parent, tx, packet, proof, signals)
            cases[name]["witness_and_prove_seconds"] = elapsed
            fixtures.append((parent, tx, packet, proof, signals))

        require(cases["first"]["public_inputs"] != cases["second"]["public_inputs"], "two instances need distinct views")
        _, _, first_packet, first_proof, _ = fixtures[0]
        parent, tx, _, _, second_signals = fixtures[1]
        rejected_offline = command(args.snarkjs, "groth16", "verify", vk, second_signals, first_proof, cwd=out, expected=1)
        require("Invalid proof" in rejected_offline, "unexpected offline rejection reason")
        cases["mismatched-proof"] = script_spend("mismatched-proof", parent, tx, first_packet, first_proof,
                                                second_signals, rejected=True)
        controls["mismatched_proof_offline"] = "rejected"
    altered = draft(parent, (tx.outputs[0], replace(tx.outputs[1], value=tx.outputs[1].value - 1)))
    witness("changed-output", executing_preimage(altered, parent), expected=1)
    report = dict(schema="4thgraph.spv-token.same-spend-evidence/1", scope="isolated fixed transfer test only",
                  profile=profile, profile_sha256=identity.hex(), toolchain_revision=LINKER,
                  reference_successor_payment=SUCCESSOR_PAYMENT, public_fields=FIELDS,
                  circuit=dimensions, parameters=parameters, verifier_script_sha256=sha256(lock).hexdigest(),
                  verifier_script_bytes=len(lock), script_code_offset=code_offset, cases=cases,
                  controls={**controls, "changed_output_witness": "rejected"},
                  chain_inclusion="not_run", recursive_lineage="not_run")
    if args.issued_first_payment:
        del report["reference_successor_payment"]
        report.update(scope="anchored first issuance and fixed proof-enforcing payment; isolated test only",
                      issuance=issuance, ordered_outputs_sha256d=output_hash.hex())
        report["successors"] = [
            {"outpoint": point, "holder": owner, "units": units, "satoshis": output.value,
             "lock_sha256": sha256(output.script).hexdigest(), "requires_same_spend_proof": False}
            for point, owner, units, output in zip(cases["first-issued-payment"]["successor_outpoints"],
                                                  (profile["recipient"], profile["mint_holder"]),
                                                  profile["successor_units"], outputs, strict=True)
        ]
    write(out / "same-spend-report.json", report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("output", "toolchain", "circom", "snarkjs", "ptau"):
        parser.add_argument("--" + name, type=lambda p: Path(p).resolve(), required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--successor-report", type=lambda p: Path(p).resolve())
    source.add_argument("--issued-first-payment", action="store_true")
    parser.add_argument("--ptau-sha256", required=True)
    args = parser.parse_args()
    try:
        require(command("git", "rev-parse", "HEAD", cwd=args.toolchain).strip() == LINKER
                and not command("git", "status", "--porcelain", cwd=args.toolchain).strip(),
                "use a clean #240 linker checkout at the pinned revision")
        sys.path[:0] = [str(args.toolchain / "src"), str(ACCEPTANCE)]
        run(args)
    except (KeyError, OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"same-spend test failed: {error}\n")
    print(args.output / "same-spend-report.json")


if __name__ == "__main__":
    main()
