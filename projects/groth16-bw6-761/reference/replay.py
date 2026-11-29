"""Exercise all three WASM exports and validate actual parent/spend pairs in pinned chain-gang."""

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
from time import perf_counter

from build import ABI, BASE_FINAL_POWER, BASE_LAYOUT, PROJECT, InvalidFixedKey, canonical, compile_template, digest
from fourthgraph.benchmark.validation import (
    ACTIVATION_HEIGHT, CONTEXT_PIN, SPEND_HEIGHT, UTXO_HEIGHT, Node,
    chain_metadata, stack_profile, timed,
)
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.differential import is_chain_gang_script_rejection
from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Output, Transaction
from fourthgraph.verification.bls12381.build import ArithmeticPlan, ForthVerifier
from fourthgraph.verification.bls12381.verifier import public_signals

DEFAULT_FIXTURES = PROJECT / "versions/v0.1.0/fixtures"


def check(description, actual, expected):
    if actual != expected:
        raise RuntimeError(f"{description} differed from expectation")


def read_json(path):
    return json.loads(path.read_bytes())


def make_transactions(lock, unlock, funding_txid=b"\x77" * 32):
    parent = Transaction((Input(funding_txid, 0),), (Output(100_000, lock),), version=2)
    spend = Transaction((Input(parent.txid_wire(), 0, unlock),), (Output(99_000, b"\x51"),), version=2)
    return parent, spend


def chain_check(parent, spend):
    try:
        validate_at_heights(spend, [parent], spend_height=SPEND_HEIGHT,
                            activation_height=ACTIVATION_HEIGHT, utxo_heights=(UTXO_HEIGHT,))
    except ValueError as error:
        if not is_chain_gang_script_rejection(error):
            raise
        return str(error)
    return None


def measure(lock, unlock, samples):
    parent, spend = make_transactions(lock, unlock)
    error, median_ms = timed(lambda: chain_check(parent, spend), samples)
    check("timed chain-gang verdict", error, None)
    return {
        "lock_bytes": len(lock), "unlock_bytes": len(unlock),
        "script_total_bytes": len(lock) + len(unlock),
        "parent_bytes": len(parent.serialize()), "spend_bytes": len(spend.serialize()),
        "transaction_total_bytes": len(parent.serialize()) + len(spend.serialize()),
        "validation_median_ms": median_ms, "validation_samples": samples,
        "stack": stack_profile(lock, unlock),
    }


def measure_bls(fixture_path, samples):
    """Reuse the existing Chronicle projective-cofactor backend on the matched fixture."""
    bls = PROJECT.parent / "groth16-bls12-381"
    plan_path = bls / "versions/v0.14.0/replay-plan-projective-cofactor.json"
    plan = read_json(plan_path)
    source = bls / plan["source"]
    fixture = read_json(fixture_path)
    signals = public_signals(json.dumps(fixture["public_input"]))
    start = perf_counter()
    verifier = ForthVerifier(json.dumps(fixture["verification_key"]), source.read_bytes(), source_path=source,
                             witness_layout=plan["witness_layout"], entry=plan["entry"], script_era="chronicle",
                             plan=ArithmeticPlan(**plan["script_eras"]["chronicle"]["arithmetic_plan"]))
    lock = verifier.compile(signals, compact=True)
    compile_ms = (perf_counter() - start) * 1000
    start = perf_counter()
    witness = verifier.witness(signals, json.dumps(fixture["proof"]), sources=signals)
    witness_ms = (perf_counter() - start) * 1000
    return {
        "build_ms": round(compile_ms, 3), "witness_generation_ms": round(witness_ms, 3),
        "fixture_sha256": digest(fixture_path.read_bytes()),
        "lock_sha256": digest(lock), "unlock_sha256": digest(witness),
        "source_sha256": digest(source.read_bytes()), "arithmetic_plan_sha256": digest(plan_path.read_bytes()),
        "layout": plan["witness_layout"], **measure(lock, witness, samples),
    }


def mutate_coordinate(packet, index, value):
    start = index * 96
    return packet[:start] + value.to_bytes(96, "little") + packet[start + 96:]


def replay(bundle, fixtures, *, node, samples, bsv_node=None):
    descriptor = read_json(bundle / "descriptor.json")
    check("descriptor ABI", descriptor["abi"], ABI)
    layout = descriptor.get("arithmetic_layout", BASE_LAYOUT)
    final_power = descriptor.get("final_power", BASE_FINAL_POWER)
    options = {"layout": layout, "final_power": final_power}
    module = bundle / "verifier.wasm"
    module_hash = digest(module.read_bytes())
    cases = {}

    def invoke(name, op, expected, **arguments):
        request = {"template_id": descriptor["template_id"], "profile": descriptor["profile"], **arguments}
        run = subprocess.run([node, "--no-warnings", str(PROJECT / "contract/invoke.mjs"),
                              str(module), module_hash, op], input=canonical(request),
                             check=True, capture_output=True)
        result = json.loads(run.stdout)
        check(f"{name} WASM status", result["status"], expected)
        if expected in {"Match", "Constructed", "Assembled"}:
            check(f"{name} template ID", result["template_id"], descriptor["template_id"])
            check(f"{name} public input", result["public_input"], descriptor["public_input"])
        cases[name] = result["status"]
        return result

    spec = read_json(fixtures / "public-9.json")
    params = {"public_input": spec["public_input"]}
    other_statement = read_json(fixtures / "public-16.json")
    other_spec = read_json(fixtures / "other-vk.json")
    lock_hex = invoke("construct", "construct_lock", "Constructed", **params)["lock"]
    lock = bytes.fromhex(lock_hex)
    check("constructed bytes", lock, (bundle / "template.script").read_bytes())
    check("constructed digest", digest(lock), descriptor["script_sha256"])
    check("constructed length", len(lock), descriptor["script_bytes"])
    start = perf_counter()
    compiled, expected_descriptor, _ = compile_template(spec, **options)
    optimized_build_ms = (perf_counter() - start) * 1000
    check("compiled bytes", lock, compiled)
    check("compiler descriptor", descriptor, expected_descriptor)
    invoke("recognize", "recognize", "Match", lock=lock_hex)
    invoke("wrong-template-id", "construct_lock", "NoMatch", template_id="00" * 32, **params)
    invoke("lock-byte-mutation", "recognize", "NoMatch", lock=lock_hex[:-2] + "00")
    invoke("wrong-profile", "construct_lock", "UnsupportedProfile", profile="groth16-bw6-761-bsb22", **params)
    invoke("wrong-statement-construction", "construct_lock", "StatementMismatch",
           public_input=other_statement["public_input"])

    proofs = {name: bytes.fromhex(packet) for name, packet in read_json(fixtures / "proofs.json").items()}
    prime = int(descriptor["base_field_modulus"], 16)
    malformed = {
        "short-proof": proofs["public-9"][:-1],
        "coordinate-equals-p": mutate_coordinate(proofs["public-9"], 0, prime),
        "out-of-range-sign-bit": mutate_coordinate(proofs["public-9"], 0, 1 << 767),
    }
    for name, packet in malformed.items():
        invoke(name, "assemble_unlock", "InvalidProofEncoding", lock=lock_hex, proof=packet.hex(), **params)
    invoke("wrong-statement-assembly", "assemble_unlock", "StatementMismatch", lock=lock_hex,
           proof=proofs["public-9"].hex(), public_input=other_statement["public_input"])
    invoke("noncanonical-proof-hex", "assemble_unlock", "InvalidProofEncoding", lock=lock_hex,
           proof=proofs["public-9"].hex().upper(), **params)

    verdicts = {}
    node_verdicts = {}

    def record(name, lock_script, unlock_script, expected):
        parent, spend = make_transactions(lock_script, unlock_script)
        start = perf_counter()
        error = chain_check(parent, spend)
        duration = (perf_counter() - start) * 1000
        check(f"{name} chain-gang verdict {error!r}", error is None, expected)
        if bsv_node is not None:
            verdict, = bsv_node.verdicts(spend, [parent], timeout_us=8_000_000)
            check(f"{name} BSV Node verdict", verdict, expected)
            node_verdicts[name] = verdict
        verdicts[name] = {
            "accepted": error is None, "error": error, "elapsed_ms": round(duration, 3),
            "parent_txid": parent.txid(), "spend_txid": spend.txid(),
            "lock_sha256": digest(lock_script), "unlock_sha256": digest(unlock_script),
        }

    def assemble(name, packet):
        value = invoke(name, "assemble_unlock", "Assembled", lock=lock_hex, proof=packet.hex(), **params)
        unlock = bytes.fromhex(value["unlock"])
        check(f"{name} witness serialization", unlock, push(packet))
        return unlock

    positive = assemble("assemble-valid", proofs["public-9"])
    record("valid", lock, positive, True)
    record("second-valid-proof", lock, assemble("assemble-second-valid", proofs["public-9-second"]), True)
    for name in ("public-16", "other-vk", "wrong-c"):
        record(name, lock, assemble(f"assemble-{name}", proofs[name]), False)

    other_lock, other_desc, _ = compile_template(other_spec, **options)
    other_statement_lock, statement_desc, _ = compile_template(other_statement, **options)
    for name, wrong_lock, wrong_desc in (("vk", other_lock, other_desc),
                                        ("statement", other_statement_lock, statement_desc)):
        check(f"different {name} ID", wrong_desc["template_id"] != descriptor["template_id"], True)
        invoke(f"recognize-other-{name}", "recognize", "NoMatch", lock=wrong_lock.hex())
        invoke(f"assemble-other-{name}", "assemble_unlock", "NoMatch",
               lock=wrong_lock.hex(), proof=proofs["public-9"].hex(), **params)
    record("other-vk-positive-control", other_lock, push(proofs["other-vk"]), True)
    record("other-statement-positive-control", other_statement_lock, push(proofs["public-16"]), True)
    record("original-proof-under-other-vk", other_lock, positive, False)
    record("original-proof-under-other-statement", other_statement_lock, positive, False)

    # These canonical packets assemble on purpose. Script owns algebraic validity.
    for name, packet in {
        "g1-infinity-encoding": mutate_coordinate(mutate_coordinate(proofs["public-9"], 0, 0), 1, 0),
        "g2-infinity-encoding": mutate_coordinate(mutate_coordinate(proofs["public-9"], 2, 0), 3, 0),
        "g1-off-curve": mutate_coordinate(proofs["public-9"], 1, 1),
        "g2-off-curve": mutate_coordinate(mutate_coordinate(proofs["public-9"], 2, 0), 3, 1),
        "g1-order-two": mutate_coordinate(mutate_coordinate(proofs["public-9"], 0, 1), 1, 0),
        "g2-order-three": mutate_coordinate(mutate_coordinate(proofs["public-9"], 2, 0), 3, 2),
    }.items():
        record(name, lock, assemble(f"assemble-{name}", packet), False)
    for name, packet in malformed.items():
        record(name, lock, push(packet), False)
    record("extra-stack-item", lock, b"\x00" + positive, False)
    record("empty-unlock", lock, b"", False)

    build_rejections = {}
    invalid_keys = (
        ("off-curve-vk", "beta", (0, 1)),
        ("small-order-vk", "delta", (0, 2)),
    )
    for name, field, coordinates in invalid_keys if layout != BASE_LAYOUT else invalid_keys[:1]:
        invalid_vk = deepcopy(spec)
        invalid_vk["verification_key"][field] = [value.to_bytes(96, "big").hex() for value in coordinates]
        if layout == BASE_LAYOUT:
            invalid_vk_lock, _, _ = compile_template(invalid_vk)
            record(name, invalid_vk_lock, positive, False)
        else:
            try:
                compile_template(invalid_vk, **options)
            except InvalidFixedKey:
                build_rejections[name] = True
            else:
                raise RuntimeError(f"compiler accepted {name}")

    start = perf_counter()
    baseline_layout = layout == BASE_LAYOUT
    if final_power != BASE_FINAL_POWER:
        reference_name = "binary-final-power"
        baseline, _, _ = compile_template(spec, layout=layout)
    else:
        reference_name = "unoptimized" if baseline_layout else "v0.1.0"
        baseline, _, _ = compile_template(spec, optimize=not baseline_layout)
    baseline_build_ms = (perf_counter() - start) * 1000
    record(f"{reference_name}-valid", baseline, positive, True)
    if not baseline_layout:
        invoke(f"recognize-{reference_name}", "recognize", "NoMatch", lock=baseline.hex())
        invoke(f"assemble-{reference_name}", "assemble_unlock", "NoMatch", lock=baseline.hex(),
               proof=proofs["public-9"].hex(), **params)
    return {
        "template_id": descriptor["template_id"], "lock_sha256": descriptor["script_sha256"],
        "wasm_sha256": module_hash, "wasm_bytes": module.stat().st_size, "wasm": cases, "replay": verdicts,
        "chain_gang": chain_metadata(), "transaction_version": 2,
        "heights": {"chronicle_activation": ACTIVATION_HEIGHT, "utxo": UTXO_HEIGHT, "spend": SPEND_HEIGHT},
        "optimized": {"build_ms": round(optimized_build_ms, 3), **measure(lock, positive, samples)},
        reference_name: {
            "build_ms": round(baseline_build_ms, 3), **measure(baseline, positive, samples),
        },
        **({} if baseline_layout else {"arithmetic_layout": layout, "build_rejections": build_rejections}),
        **({"final_power": final_power} if final_power != BASE_FINAL_POWER else {}),
        "bls12_381_comparison": measure_bls(fixtures / "bls12-381-comparison.json", samples),
        **({"bsv_node": {"version": bsv_node.version, "verdicts": node_verdicts}} if bsv_node else {}),
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("bundle", type=Path)
    cli.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    cli.add_argument("--output", type=Path)
    cli.add_argument("--node", default="node")
    cli.add_argument("--samples", type=int, default=5)
    cli.add_argument("--with-bsv-node", action="store_true", help="also run verifyscript on isolated regtest")
    args = cli.parse_args()
    if args.samples < 1:
        cli.error("--samples must be positive")
    engine = chain_metadata()
    if engine["commit"] != CONTEXT_PIN:
        cli.error(f"chain-gang {CONTEXT_PIN} required; found {engine}")
    bsv_node = None
    if args.with_bsv_node:
        if not os.environ.get("REGTEST_URL") or not os.environ.get("REGTEST_COOKIE"):
            cli.error("--with-bsv-node requires the isolated regtest RPC and cookie")
        bsv_node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"])
    document = json.dumps(replay(args.bundle, args.fixtures, node=args.node,
                                 samples=args.samples, bsv_node=bsv_node), sort_keys=True, indent=2) + "\n"
    if args.output:
        args.output.write_text(document)
    else:
        print(document, end="")


if __name__ == "__main__":
    main()
