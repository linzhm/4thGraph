"""Compile and exercise the fixture-only Demo-70 Groth16 statement."""

import argparse
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import shutil
from struct import unpack
import subprocess
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[3]
APP = ROOT / "projects/spv-token"
ACCEPTANCE = APP / "acceptance"
REFERENCE = ROOT / "projects/groth16/reference"
CIRCUIT_NAME = "demo70_statement"
TOOLCHAIN = "a83f59c8a2a5c23fd30b1bb9def1e87dd51d92b3"
SOURCES = (
    "projects/spv-token/circuits/demo70_statement.circom",
    "projects/groth16/circuits/sha256_bytes.circom",
    "projects/groth16/circuits/mimo_relation.circom",
)
STAGE = "fixture_statement_only"
CARDANO_TEST_PTAU = {
    "64085232624af7faf4c5dc7dd0e02ba161c0be74ee1763106c2dca230c5d42dd": "pot23_final_16.ptau",
    "00265eab7bf0872de844e65199f985ce54caeebd292a7ac68d574264d08d12ad": "pot23_final_19.ptau",
}
CARDANO_TEST_DIRECTORY = "https://cardano-trusted-setup-test.s3.us-east-2.amazonaws.com/Cardano-PPOT-Results/"


def write(path, document):
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def checksum(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def check(ok, message):
    if not ok:
        raise ValueError(message)


def command(*args, cwd):
    result = subprocess.run(args, cwd=cwd, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if result.returncode:
        raise ValueError(f"{Path(args[0]).name} exited {result.returncode}: {result.stdout.strip()}")
    return result.stdout


def section(path, expected_magic, index, limit):
    with path.open("rb") as stream:
        magic, _, count = unpack("<4sII", stream.read(12))
        check(magic == expected_magic and count < 100, f"invalid binary artifact: {path.name}")
        for _ in range(count):
            number, size = unpack("<IQ", stream.read(12))
            if number == index:
                check(0 < size <= limit, f"invalid header size: {path.name}")
                header = stream.read(size)
                check(len(header) == size, f"truncated header: {path.name}")
                return header
            stream.seek(size, os.SEEK_CUR)
    raise ValueError(f"missing header: {path.name}")


def r1cs_dimensions(path):
    from field import R

    width, scalar, variables, outputs, public, private, _, constraints = unpack(
        "<I32sIIIIQI", section(path, b"r1cs", 1, 256),
    )
    check(width == 32 and int.from_bytes(scalar, "little") == R, "expected BLS12-381 R1CS")
    domain = 1 << (constraints + public + outputs).bit_length()
    return {"constraints": constraints, "variables": variables, "public_inputs": public,
            "public_outputs": outputs, "private_inputs": private, "required_domain": domain,
            "domain_exponent": domain.bit_length() - 1}


def check_zkey(path, dimensions):
    from field import Q, R

    protocol = unpack("<I", section(path, b"zkey", 1, 4))[0]
    header = section(path, b"zkey", 2, 4096)
    q_width, base, r_width, scalar, variables, public, domain = unpack("<I48sI32sIII", header[:100])
    check((protocol, q_width, r_width) == (1, 48, 32)
          and int.from_bytes(base, "little") == Q and int.from_bytes(scalar, "little") == R,
          "expected BLS12-381 Groth16 key")
    check(variables == dimensions["variables"] and public == dimensions["public_inputs"]
          and domain == dimensions["required_domain"], "proving key uses a different dimension or domain")
    return domain


def verify_statement(vk_path, vk_pin, public, proof_path):
    """Use the verifier's local VK selection and the repo's independent pairing code."""
    from demo70_context import read
    from snarkjs_adapter import load_artifacts
    from verifier import verify_host

    check(checksum(vk_path) == vk_pin, "verification key differs from the local pin")
    key, inputs, proof = load_artifacts(read(vk_path), read(proof_path), public)
    return verify_host(key, inputs, proof)


def require_toolchain(toolchain):
    check(command("git", "-C", toolchain, "rev-parse", "HEAD", cwd=ROOT).strip() == TOOLCHAIN
          and not command("git", "-C", toolchain, "status", "--porcelain", cwd=ROOT).strip(),
          "use the clean pinned 4thGraph toolchain checkout")


def compile_circuit(circom, out, sources):
    for source in sources:
        copy = out / source
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / source, copy)
    version = command(circom, "--version", cwd=out).strip()
    check("circom compiler 2.2.3" in version.splitlines(), "use Circom 2.2.3")
    build_log = command(circom, sources[0], "-l", "projects/spv-token/circuits",
                        "--prime", "bls12381", "--r1cs", "--wasm", "--O1", cwd=out)
    (out / "compile.log").write_text(build_log, encoding="utf-8")
    return version


def compile_fixture(args, out):
    from demo70_context import build_context, write_include

    require_toolchain(args.toolchain)
    replay = out / "replay"
    command(sys.executable, ACCEPTANCE / "run.py", "--toolchain", args.toolchain, "--output", replay, cwd=ROOT)
    context = build_context(replay)
    write(out / "context.json", context)
    include = out / SOURCES[0].replace(f"{CIRCUIT_NAME}.circom", "demo70_context.circom")
    include.parent.mkdir(parents=True)
    write_include(context, include)
    return context, compile_circuit(args.circom, out, SOURCES), include


def witness_inputs(context, index, public):
    return {**dict(zip(context["public_fields"], public, strict=True)),
            "selected": [int(i == index) for i in range(len(context["rows"]))]}


def setup_test_key(args, out, r1cs, dimensions, label):
    ptau = args.ptau
    check(checksum(ptau) == args.ptau_sha256, "prepared phase-one file differs from the supplied pin")
    zkey = out / f"{label}.TEST-ONLY.zkey"
    vk = out / f"{label}.TEST-ONLY.vk.json"
    started = perf_counter()
    command(args.snarkjs, "groth16", "setup", r1cs, ptau, zkey, cwd=out)
    command(args.snarkjs, "zkey", "export", "verificationkey", zkey, vk, cwd=out)
    vk_pin = checksum(vk)
    published = CARDANO_TEST_PTAU.get(args.ptau_sha256)
    parameters = {
        "phase_one": {"file": ptau.name, "sha256": args.ptau_sha256, "bytes": ptau.stat().st_size,
                      "source": CARDANO_TEST_DIRECTORY + published if published else "local_file"},
        "phase_two": "local initial snarkjs Groth16 key with no circuit-specific contribution",
        "prover": {"name": "snarkjs groth16", "launcher_sha256": checksum(args.snarkjs)},
        "evaluation_domain": check_zkey(zkey, dimensions),
        "setup_seconds": perf_counter() - started,
        "zkey": {"file": zkey.name, "sha256": checksum(zkey), "bytes": zkey.stat().st_size},
        "vk": {"file": vk.name, "sha256": vk_pin, "bytes": vk.stat().st_size, "approval": "test_only"},
    }
    return zkey, vk, vk_pin, parameters


def prove_rows(args, out, context, manifest):
    from demo70_context import public_signals, read
    from fourthgraph.bsv.transaction import Transaction

    r1cs = out / f"{CIRCUIT_NAME}.r1cs"
    wasm = out / f"{CIRCUIT_NAME}_js/{CIRCUIT_NAME}.wasm"
    witness_js = wasm.parent / "generate_witness.js"
    zkey, vk, vk_pin, manifest["parameters"] = setup_test_key(args, out, r1cs, manifest["circuit"], "demo70")

    rows, results = context["rows"], []
    for i, row in enumerate(rows):
        proof_dir = out / "statements" / f"{row['stage']}.{row['vout']}"
        proof_dir.mkdir(parents=True)
        public = row["public_signals"]
        request = read(out / "replay" / f"demo-{row['stage']}.input.json")
        tx = Transaction.parse(bytes.fromhex(request["transaction_hex"]))
        independently_selected = public_signals(context["policy_sha256"], bytes.fromhex(context["receipt_domain_hex"]),
                                                tx, row["vout"])
        check(public == independently_selected, "recipient recomputed different public inputs")

        inputs, witness = proof_dir / "input.json", proof_dir / "witness.wtns"
        proof, public_file = proof_dir / "proof.json", proof_dir / "public.json"
        write(inputs, witness_inputs(context, i, public))
        started = perf_counter()
        command("node", witness_js, wasm, inputs, witness, cwd=out)
        witness_seconds = perf_counter() - started
        started = perf_counter()
        command(args.snarkjs, "groth16", "prove", zkey, witness, proof, public_file, cwd=out)
        prover_seconds = perf_counter() - started
        check(read(public_file) == public, "prover reported different public inputs")
        started = perf_counter()
        check(verify_statement(vk, vk_pin, independently_selected, proof), "independent verifier rejected proof")
        verifier_seconds = perf_counter() - started
        results.append({
            "stage": row["stage"], "role": row["role"], "kind": row["kind"], "outpoint": row["outpoint"],
            "public_signals": public, "proof": str(proof.relative_to(out)), "proof_sha256": checksum(proof),
            "proof_bytes": proof.stat().st_size, "witness_bytes": witness.stat().st_size,
            "transaction_bytes": len(tx.serialize()), "witness_seconds": witness_seconds,
            "prover_seconds": prover_seconds, "independent_verifier_seconds": verifier_seconds,
            "statement_verification": "accepted_with_test_only_vk",
            "script_receipt": f"replay/demo-{row['stage']}.json",
        })

    r1 = next(i for i, row in enumerate(rows) if row["role"] == "r1")
    sibling = next(i for i, row in enumerate(rows) if row["role"] == "merge-change")
    r1_proof = out / results[r1]["proof"]
    check(not verify_statement(vk, vk_pin, rows[sibling]["public_signals"], r1_proof),
          "independent verifier accepted an inert sibling public input")
    bad = out / "wrong-selection.input.json"
    write(bad, witness_inputs(context, sibling, rows[r1]["public_signals"]))
    outcome = subprocess.run(["node", witness_js, wasm, bad, out / "wrong-selection.wtns"], cwd=out,
                             text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    check(outcome.returncode != 0 and "Assert Failed" in outcome.stdout
          and not (out / "wrong-selection.wtns").exists(), "wrong selection did not fail the witness assertion")
    (out / "wrong-selection.log").write_text(outcome.stdout, encoding="utf-8")
    manifest.update(statement_proofs=results, controls={
        "sibling_public_inputs": "proof_rejected", "wrong_selection": "witness_assertion_rejected",
    })


def run(args):
    from demo70_context import FIELDS

    out = args.output
    out.mkdir()
    context, compiler_version, include = compile_fixture(args, out)
    r1cs = out / f"{CIRCUIT_NAME}.r1cs"
    wasm = out / f"{CIRCUIT_NAME}_js/{CIRCUIT_NAME}.wasm"
    dimensions = r1cs_dimensions(r1cs)
    check((dimensions["public_inputs"], dimensions["public_outputs"], dimensions["private_inputs"])
          == (4, 0, len(context["rows"])), "mismatched circuit or witness dimensions")
    manifest = {
        "scope": STAGE, "policy_sha256": context["policy_sha256"],
        "profile_sha256": context["profile_sha256"], "toolchain_revision": TOOLCHAIN,
        "app_revision": command("git", "rev-parse", "HEAD", cwd=ROOT).strip(),
        "context_sha256": checksum(out / "context.json"), "context_include_sha256": checksum(include),
        "public_inputs": FIELDS, "witness_schema": {"selected": "one-hot index in context.json rows"},
        "circuit": {**dimensions, "curve": "bls12381", "compiler": compiler_version,
                    "r1cs_sha256": checksum(r1cs), "r1cs_bytes": r1cs.stat().st_size,
                    "wasm_sha256": checksum(wasm), "wasm_bytes": wasm.stat().st_size},
        "verifier": {"name": "projects/groth16/reference/verifier.py:verify_host",
                     "source_sha256": checksum(REFERENCE / "verifier.py")},
        "script_binding": "independent offline replay of the preexisting fixture input authorization",
        "proof_enforcing_script": "not_run", "recursive_verification_and_renewal": "not_run",
        "approved_parameters_and_vk": "unavailable",
        "status": "compiled",
    }
    path = out / "statement-report.json"
    write(path, manifest)
    if args.ptau:
        prove_rows(args, out, context, manifest)
        manifest["status"] = "verified_with_test_only_parameters"
        write(path, manifest)
    return path


def absolute_path(value):
    return Path(value).expanduser().absolute()


def configure_imports(toolchain):
    sys.path[:0] = [str(toolchain / "src"), str(ACCEPTANCE), str(REFERENCE), str(ROOT)]


def verify_main(arguments):
    parser = argparse.ArgumentParser(prog="build_demo70_statement.py verify",
                                     description="Verify a test statement with a locally pinned key.")
    parser.add_argument("--toolchain", type=absolute_path, required=True)
    parser.add_argument("--vk", type=absolute_path, required=True)
    parser.add_argument("--vk-sha256", required=True)
    parser.add_argument("--proof", type=absolute_path, required=True)
    parser.add_argument("--request", type=absolute_path, required=True, help="native spend request for the payment")
    parser.add_argument("--outpoint", required=True)
    args = parser.parse_args(arguments)
    configure_imports(args.toolchain)
    from demo70_context import PROFILE, digest, public_signals, read
    from fourthgraph.bsv.transaction import Transaction

    try:
        _, vout = args.outpoint.split(":")
        slot = int(vout)
        tx = Transaction.parse(bytes.fromhex(read(args.request)["transaction_hex"]))
        check(f"{tx.txid()}:{slot}" == args.outpoint, "payment bytes do not match the selected outpoint")
        policy = read(PROFILE)["policy"]
        domain = policy["proof"]["receipt_hash_domain"].encode()
        domain += bytes.fromhex(policy["proof"]["receipt_hash_domain_terminator"])
        public = public_signals(digest(policy), domain, tx, slot)
        accepted = verify_statement(args.vk, args.vk_sha256, public, args.proof)
    except (ValueError, KeyError, OSError) as error:
        parser.exit(1, f"Demo-70 statement verification failed: {error}\n")
    print(json.dumps({"scope": STAGE, "outpoint": args.outpoint, "public_signals": public,
                      "vk_sha256": args.vk_sha256, "statement_accepted": accepted,
                      "script": "unchecked", "recursive_verification_and_renewal": "not_run"}, indent=2))
    return 0 if accepted else 2


def main():
    if sys.argv[1:2] == ["verify"]:
        return verify_main(sys.argv[2:])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--toolchain", type=absolute_path, required=True)
    parser.add_argument("--circom", type=absolute_path, required=True)
    parser.add_argument("--snarkjs", type=absolute_path)
    parser.add_argument("--ptau", type=absolute_path)
    parser.add_argument("--ptau-sha256")
    parser.add_argument("--output", type=absolute_path, required=True)
    args = parser.parse_args()
    if args.ptau is not None and (args.snarkjs is None or args.ptau_sha256 is None):
        parser.error("--ptau requires --ptau-sha256 and --snarkjs")
    configure_imports(args.toolchain)
    try:
        path = run(args)
    except (ImportError, ValueError, KeyError, OSError) as error:
        parser.exit(1, f"Demo-70 statement build failed: {error}\n")
    print(path)


if __name__ == "__main__":
    raise SystemExit(main())
