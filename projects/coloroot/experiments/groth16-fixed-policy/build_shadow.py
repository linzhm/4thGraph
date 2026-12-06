"""Build the comparison in the pinned production linker's interpreter."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile, copytree
from time import perf_counter

from fourthgraph.bsv.script import script_operations
from fourthgraph.compiler.api import BuildRequest, build
from fourthgraph.compiler.verifier_link import Groth16Link
from fourthgraph.verification.bls12381.verifier import public_signals


def compile_variant(args, name, parameters, bindings, *, fixed=False):
    output = args.output / name
    component = output / "verifier-component" / "source"
    copytree(args.setup / "verifier-component" / "source", component)
    config = component / "link.json"
    config.write_text(json.dumps(parameters, indent=2, sort_keys=True) + "\n")
    linker = Groth16Link(config)
    source = args.spv / "projects/spv-token/acceptance/token-proof-companion.fth"
    if fixed:
        copyfile(source.with_name("token-proof-values.fth"), output / "token-proof-values.fth")
        copyfile(Path(__file__).with_name("view-packet.fth"), output / "view-packet.fth")
        original = source.read_text()
        if original.count("same-spend-public-packet") != 1:
            raise ValueError("expected a single public-packet call in the pinned companion")
        source = output / source.name
        source.write_text("REQUIRE view-packet.fth\n" + original.replace(
            "same-spend-public-packet", "fixed-policy-view-packet"))
    start = perf_counter()
    receipt = build(BuildRequest(source, "continuing-proof-companion", "script-builder", bindings),
                    linked_verifier=linker)
    elapsed = perf_counter() - start
    lock = bytes.fromhex(receipt["artifact"]["script_hex"])
    (output / "verifier.script").write_bytes(lock)
    (output / "arithmetic.script").write_bytes(linker.component)
    return linker, {"arithmetic_bytes": len(linker.component), "lock_bytes": len(lock),
                    "lock_sha256": sha256(lock).hexdigest(), "build_seconds": elapsed}


def compile_all(args):
    setup = json.loads((args.setup / "build.json").read_bytes())
    parameters = json.loads((args.setup / "verifier-component/source/link.json").read_bytes())
    if (parameters["verification_key_sha256"] != setup["parameters"]["vk_sha256"]
            or parameters["public_inputs"] != [{"bits": 128}] * 4):
        raise ValueError("retained linker configuration differs from the approved verifier setup")
    policy = bytes.fromhex(setup["policy_digest"])
    policy_scalars = [int.from_bytes(policy[:16], "big"), int.from_bytes(policy[16:], "big")]
    signals = public_signals(args.public_signals.read_bytes())
    if list(signals[:2]) != policy_scalars:
        raise ValueError("archived proof uses a different policy")
    proof = args.proof.read_text()
    bindings = {"policy-packet": b"".join(value.to_bytes(16, "little") for value in policy_scalars),
                "holder-key": bytes.fromhex(args.holder), "binding-key": bytes.fromhex(args.binding_key)}
    baseline, baseline_stats = compile_variant(args, "baseline", parameters, bindings)
    if (args.output / "baseline/verifier.script").read_bytes() != (args.setup / "verifier.script").read_bytes():
        raise ValueError("baseline does not reproduce the approved companion lock")
    report = {"baseline": baseline_stats}
    fixed_inputs = [*policy_scalars, *parameters["public_inputs"][2:]]
    fixed = parameters | {"public_inputs": fixed_inputs}
    per_round = fixed | {"arithmetic_plan": fixed["arithmetic_plan"] | {"miller_reductions": "per-round"}}
    variants = {"baseline": baseline}
    for name, config in (("fixed-policy", fixed), ("fixed-policy-per-round", per_round)):
        variants[name], report[name] = compile_variant(args, name, config, bindings, fixed=True)
    original_packet, _ = script_operations(baseline.verifier.witness(signals, proof, sources=baseline.inputs))
    for name, linker in variants.items():
        witness = linker.verifier.witness(signals, proof, sources=linker.inputs)
        packet, _ = script_operations(witness)
        if packet != original_packet:
            raise ValueError("a shadow verifier changed the archived proof packet")
        (args.output / name / "archived-witness.script").write_bytes(witness)
        report[name].update(archived_witness_bytes=len(witness), proof_packet_bytes=len(packet))
    wrong = fixed | {"public_inputs": [fixed_inputs[0] ^ 1, *fixed_inputs[1:]]}
    compile_variant(args, "wrong-policy", wrong, bindings, fixed=True)
    (args.output / "build-comparison.json").write_text(json.dumps(report, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("setup", "spv", "proof", "public-signals", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--holder", required=True)
    parser.add_argument("--binding-key", required=True)
    compile_all(parser.parse_args())


if __name__ == "__main__":
    main()
