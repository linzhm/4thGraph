"""Build the paired template and replay its transaction inputs with independent engines."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from time import perf_counter

from build import PROJECT, build_bundle
from fourthgraph.benchmark.admission import submit_and_mine
from fourthgraph.benchmark.validation import CONTEXT_PIN, Node, chain_metadata, stack_profile, timed
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.bsv.differential import is_chain_gang_script_rejection
from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Output, Transaction, blob
from fourthgraph.replay.groth16_bn254 import FLAG, LOCK_VALUE, SPEND_FEE, fund
from fourthgraph.verification.bls12377.build import (
    COMPACT_STACK, FP2_KERNELS, HOMOGENEOUS_PAIRED, HOMOGENEOUS_ZERO_ROUNDS, JACOBIAN, KARATSUBA,
    MILLER_KERNELS, STACK_SCHEDULES, compile_template,
)
from fourthgraph.verification.bls12377.field import Q
from fourthgraph.verification.bls12377.template import (
    FIELD_BYTES, PACKET_BYTES, canonical_json, encode_limbs, g1, g2, proof_packet,
    read_key, read_proof, read_public,
)

FIXTURE = PROJECT / "versions/v0.1.0/fixture.json"
SOURCE = PROJECT / "forth/verifier.fth"
LEGACY_RUNTIME = Path(__file__).with_name("legacy_runtime.mjs")
CONTEXT = {"spend_height": 4, "activation_height": 2, "utxo_heights": (3,)}


def digest(raw):
    return sha256(raw).hexdigest()


def measured(operation, *args, **kwargs):
    start = perf_counter()
    result = operation(*args, **kwargs)
    return result, round((perf_counter() - start) * 1000, 3)


def call_legacy_wasm(bundle, manifest, entry, request, expected):
    module = bundle / manifest["module"]["file"]
    response, elapsed = measured(subprocess.run, [
        "node", "--disable-warning=ExperimentalWarning", str(LEGACY_RUNTIME), str(module),
        manifest["module"]["sha256"], entry,
    ], input=request if isinstance(request, bytes) else canonical_json(request), capture_output=True, check=True)
    result = json.loads(response.stdout)
    if result.get("status") != expected:
        raise ValueError(f"{entry} returned {result.get('status')}, expected {expected}")
    return result, elapsed


def exercise_wasm(bundle, manifest, desc, packet, lock, other_lock, previous_template=None):
    bind = {"profile": desc["profile"], "template_id": desc["template_id"]}
    construct = {**bind, "vk_sha256": desc["vk_sha256"], "public": desc["public"]}
    spend = {**bind, "lock": lock.hex(), "packet": packet.hex()}
    calls = {
        "recognize": ("recognize", {"lock": lock.hex()}, "Match"),
        "construct": ("construct_lock", construct, "Constructed"),
        "assemble": ("assemble_unlock", spend, "Assembled"),
        "lookalike": ("recognize", {"lock": (lock + b"\x61").hex()}, "TemplateMismatch"),
        "other_lock": ("recognize", {"lock": other_lock.hex()}, "TemplateMismatch"),
        "wrong_profile": ("construct_lock", {**construct, "profile": "groth16-bls12-381"}, "TemplateMismatch"),
        "wrong_key": ("construct_lock", {**construct, "vk_sha256": "00" * 32}, "TemplateMismatch"),
        "wrong_statement": ("construct_lock", {**construct, "public": ["16"]}, "TemplateMismatch"),
        "duplicate_binding": ("construct_lock", b'{"profile":"wrong",' + canonical_json(construct)[1:], "InvalidRequest"),
        "noncanonical_lock_hex": ("recognize", {"lock": lock.hex().upper()}, "TemplateMismatch"),
        "wrong_template_id": ("assemble_unlock", {**spend, "template_id": "00" * 32}, "TemplateMismatch"),
        "wrong_lock_assembly": ("assemble_unlock", {**spend, "lock": other_lock.hex()}, "TemplateMismatch"),
        "truncated_packet": ("assemble_unlock", {**spend, "packet": packet[:-1].hex()}, "InvalidWitnessEncoding"),
        "fp_overflow": ("assemble_unlock", {**spend, "packet": replace_limb(packet, 0, Q).hex()}, "InvalidWitnessEncoding"),
        "zero_hint": ("assemble_unlock", {**spend, "packet": (packet[:8*FIELD_BYTES] + bytes(12*FIELD_BYTES)).hex()},
                      "Assembled"),
    }
    if previous_template is not None:
        previous_lock, previous_desc = previous_template
        calls.update({
            "previous_kernel_lock": ("recognize", {"lock": previous_lock.hex()}, "TemplateMismatch"),
            "previous_kernel_assembly": (
                "assemble_unlock", {**spend, "lock": previous_lock.hex()}, "TemplateMismatch",
            ),
            "previous_kernel_id": (
                "construct_lock", {**construct, "template_id": previous_desc["template_id"]}, "TemplateMismatch",
            ),
        })
    report, results = {}, {}
    for label, (entry, request, expected) in calls.items():
        response, elapsed = call_legacy_wasm(bundle, manifest, entry, request, expected)
        if "template" in response and response["template"] != desc:
            raise ValueError("WASM returned a different compiler descriptor")
        report[label] = {"status": expected, "wall_ms_including_node_startup": elapsed}
        results[label] = response
    constructed = bytes.fromhex(results["construct"]["lock"])
    unlock = bytes.fromhex(results["assemble"]["unlock"])
    if constructed != lock or unlock != push(packet):
        raise ValueError("WASM output does not match canonical compiler bytes")
    return constructed, unlock, bytes.fromhex(results["zero_hint"]["unlock"]), report


def replace_limb(packet, index, value):
    offset = index * FIELD_BYTES
    return packet[:offset] + value.to_bytes(FIELD_BYTES, "little") + packet[offset + FIELD_BYTES:]


def transactions(label, lock, node, *, offline_context=None):
    if node:
        coin, funding = fund(node, 2)
        parent = Transaction((Input(funding.txid_wire(), 0),), (Output(LOCK_VALUE, lock),))
        parent = coin.unlock(parent, 0, funding, FLAG, None)
        admission = submit_and_mine(node, parent)
        if not admission["mined"]:
            raise ValueError(f"could not mine verifier parent: {admission}")
        context = {
            "spend_height": node.call("getblockcount", []) + 1,
            "activation_height": int(os.environ["SCRIPT_LAB_CHRONICLE_HEIGHT"]),
            "utxo_heights": (admission["height"],),
        }
        payee = coin.output.script
    else:
        # Complete wire transactions with an explicit, synthetic funding input.
        parent = Transaction((Input(sha256(label.encode()).digest(), 0),), (Output(LOCK_VALUE, lock),))
        context, admission, payee = CONTEXT if offline_context is None else offline_context, None, b"\x51"
    draft = Transaction((Input(parent.txid_wire(), 0),), (Output(LOCK_VALUE - SPEND_FEE, payee),))
    return parent, draft, context, admission


def verdict(witness, parent, draft, context, node, expected, samples=0):
    tx = draft.with_script(0, witness)

    def chain_check():
        try:
            validate_at_heights(tx, (parent,), **context)
        except ValueError as error:
            if not is_chain_gang_script_rejection(error):
                raise
            return False, str(error)
        return True, None

    (chain_ok, chain_error), median_ms = timed(chain_check, samples)
    if chain_ok != expected:
        raise ValueError(f"unexpected chain-gang verdict {chain_ok}: {chain_error}")
    node_info = None
    if node:
        scripts, node_ms = timed(lambda: node.verdicts(tx, (parent,), timeout_us=500_000, **context), samples)
        if scripts != [expected]:
            raise ValueError(f"unexpected BSV Node Script verdict {scripts}")
        admission = submit_and_mine(node, tx)
        if admission["mined"] != expected or admission["mempool"] != expected:
            raise ValueError(f"unexpected BSV Node admission result {admission}")
        node_info = {"input": scripts[0], "rpc_median_ms": node_ms, "admission": admission}
    return {
        "expected": expected, "chain_gang": chain_ok, "chain_gang_error": chain_error,
        "chain_gang_median_ms": median_ms, "node": node_info, "spend_txid": tx.txid(),
        "spend_bytes": len(tx.serialize()), "witness_sha256": digest(witness),
    }


def replay(label, lock, unlock, controls, node, samples, *, capture=None, offline_context=None, candidate=None):
    parent, draft, context, admission = (candidate if candidate is not None else
                                         transactions(label, lock, node, offline_context=offline_context))
    negative = {name: verdict(witness, parent, draft, context, node, False) for name, witness in controls.items()}
    accepted = verdict(unlock, parent, draft, context, node, True, samples=samples)
    if capture is not None:
        capture(label, parent, draft, context, unlock, controls)
    stack = stack_profile(lock, unlock)
    if "unavailable" in stack:
        raise ValueError(stack["unavailable"])
    stack["source"] = "4thGraph development evaluator"
    deploy_bytes = len(parent.serialize())
    return {
        "lock_bytes": len(lock), "lock_sha256": digest(lock),
        "witness_bytes": len(unlock), "script_fields_bytes": len(blob(lock)) + len(blob(unlock)),
        "deployment_txid": parent.txid(), "deployment_bytes": deploy_bytes, "deployment": admission,
        "total_tx_bytes": deploy_bytes + accepted["spend_bytes"], "stack": stack,
        "context": context, "accepted": accepted, "controls": negative,
    }


def read_case(row):
    return read_public(canonical_json(row["public"])), read_proof(canonical_json(row["proof"]))


def compile_statements(key, cases, kernels, stack_schedule, stack_limit):
    schedules = STACK_SCHEDULES if stack_limit is not None else (stack_schedule,)
    candidates, metrics = {}, {}
    for schedule in schedules:
        (public, packet), (other_public, other_packet) = cases
        (lock, descriptor), elapsed = measured(compile_template, key, public, SOURCE, stack_schedule=schedule, **kernels)
        other_lock, _ = compile_template(key, other_public, SOURCE, stack_schedule=schedule, **kernels)
        candidates[schedule] = (lock, descriptor, elapsed, other_lock)
        if stack_limit is not None:
            pairs = ((lock, push(packet)), (other_lock, push(other_packet)))
            stacks = [stack_profile(script, unlock) for script, unlock in pairs]
            for peak in stacks:
                if "unavailable" in peak:
                    raise ValueError(peak["unavailable"])
            metrics[schedule] = {
                "script_fields_bytes": max(len(blob(script)) + len(blob(unlock)) for script, unlock in pairs),
                "stack_payload_bytes": max(peak["combined_payload_bytes"] for peak in stacks),
            }
    budget = None
    if stack_limit is not None:
        eligible = [name for name in schedules if metrics[name]["stack_payload_bytes"] <= stack_limit]
        if not eligible:
            raise ValueError(f"no stack schedule fits the {stack_limit}-byte fixture budget")
        stack_schedule = min(eligible, key=lambda name: metrics[name]["script_fields_bytes"])
        budget = {"max_fixture_stack_bytes": stack_limit, "selected": stack_schedule, "schedules": metrics}
    return candidates[stack_schedule], budget


def run(output, node, samples, *, miller_kernel=JACOBIAN, fp2_kernel=KARATSUBA,
        stack_schedule=COMPACT_STACK, max_fixture_stack_bytes=None):
    engine = chain_metadata()
    if engine["commit"] != CONTEXT_PIN:
        raise ValueError(f"replay requires chain-gang pinned to {CONTEXT_PIN}")
    raw = FIXTURE.read_bytes()
    fixture = json.loads(raw)
    record = fixture["bls12_377"]
    key = read_key(canonical_json(record["vk"]))
    other_key = read_key(canonical_json(record["other_vk"]))
    public, proof = read_case(record["target"])
    other_public, other_proof = read_case(record["other_statement"])
    _, wrong_key_proof = read_case(record["other_key"])
    packet, hint_ms = measured(proof_packet, key, public, proof)
    other_statement = proof_packet(key, other_public, other_proof)
    other_vk = proof_packet(other_key, public, wrong_key_proof)
    kernels = {"miller_kernel": miller_kernel, "fp2_kernel": fp2_kernel}
    (lock, desc, build_ms, other_lock), budget = compile_statements(
        key, ((public, packet), (other_public, other_statement)), kernels, stack_schedule, max_fixture_stack_bytes,
    )
    (baseline, _), baseline_ms = measured(compile_template, key, public, SOURCE, compact=False)
    if len(lock) >= len(baseline):
        raise ValueError("compact schedule does not improve lock size on the selected fixture")
    previous_template = None
    if fp2_kernel != KARATSUBA or miller_kernel != JACOBIAN:
        if miller_kernel == HOMOGENEOUS_ZERO_ROUNDS:
            previous_kernels = {"miller_kernel": HOMOGENEOUS_PAIRED, "fp2_kernel": fp2_kernel}
        else:
            previous_kernels = {"miller_kernel": miller_kernel if fp2_kernel != KARATSUBA else JACOBIAN}
        previous_template, previous_build_ms = measured(compile_template, key, public, SOURCE, **previous_kernels)
        if desc["stack_schedule"] == COMPACT_STACK and len(lock) >= len(previous_template[0]):
            raise ValueError("the selected kernels do not improve lock size on the selected fixture")
    bundle = output / "bundle"
    manifest, bundle_ms = measured(build_bundle, bundle, lock, desc)
    lock, unlock, zero_hint, abi = exercise_wasm(bundle, manifest, desc, packet, lock, other_lock, previous_template)

    g1_torsion = encode_limbs(g1(record["g1_outside_subgroup"]))
    gx, gy = g2(record["g2_outside_subgroup"])
    g2_torsion = encode_limbs((*gx, *gy))
    controls = {
        "valid_proof_for_other_statement": push(other_statement),
        "valid_proof_for_other_vk": push(other_vk),
        "negated_proof_c": push(replace_limb(packet, 7, (-proof.c[1]) % Q)),
        "g1_a_outside_subgroup": push(g1_torsion + packet[2*FIELD_BYTES:]),
        "g1_c_outside_subgroup": push(packet[:6*FIELD_BYTES] + g1_torsion + packet[8*FIELD_BYTES:]),
        "g2_b_outside_subgroup": push(packet[:2*FIELD_BYTES] + g2_torsion + packet[6*FIELD_BYTES:]),
        "g2_b_off_curve": push(packet[:2*FIELD_BYTES] + bytes(4*FIELD_BYTES) + packet[6*FIELD_BYTES:]),
        "g1_a_off_curve": push(bytes(2*FIELD_BYTES) + packet[2*FIELD_BYTES:]),
        "fp_overflow": push(replace_limb(packet, 0, Q)),
        "truncated_packet": push(packet[:PACKET_BYTES-1]),
        "extra_stack_item": b"\x51" + unlock,
        "zero_hint_via_wasm": zero_hint,
    }
    if previous_template is not None:
        # Negation preserves B's curve and subgroup checks, so this control
        # reaches the pairing equation with a different Miller input.
        controls["negated_proof_b"] = push(replace_limb(
            replace_limb(packet, 4, (-proof.b[1][0]) % Q), 5, (-proof.b[1][1]) % Q,
        ))
    compact = replay("377-compact", lock, unlock, controls, node, samples)
    baseline_report = replay("377-baseline", baseline, unlock, {}, node, samples)

    from fourthgraph.verification.bls12381.build import ArithmeticPlan, ForthVerifier, SOURCE as SOURCE381
    from fourthgraph.verification.bls12381.verifier import PACKET_BYTES as PACKET_BYTES381, public_signals

    match381 = fixture["bls12_381_comparison"]
    fixed381 = public_signals(canonical_json(match381["public"]))
    key381 = canonical_json(match381["vk"])
    source381 = SOURCE381.read_bytes()
    verifier381 = ForthVerifier(key381, source381, script_era="chronicle")
    lock381, build381_ms = measured(verifier381.compile, fixed381)
    unlock381, hint381_ms = measured(verifier381.witness, fixed381, canonical_json(match381["proof"]))
    controls381 = {}
    if fp2_kernel != KARATSUBA:
        packet381 = unlock381[-PACKET_BYTES381:]
        if push(packet381) != unlock381:
            raise ValueError("the BLS12-381 comparison requires the fixed projective witness")
        controls381 = {
            "zero_hint": push(packet381[:8*FIELD_BYTES] + bytes(12*FIELD_BYTES)),
            "g2_b_off_curve": push(packet381[:2*FIELD_BYTES] + bytes(4*FIELD_BYTES) + packet381[6*FIELD_BYTES:]),
        }
    comparison = replay("381-compact", lock381, unlock381, controls381, node, samples)
    second_statement = replay("377-second-statement", other_lock, push(other_statement),
                              {"valid_proof_for_first_statement": unlock}, node, samples)
    output.mkdir(parents=True, exist_ok=True)
    for name, value in (("proof.packet", packet), ("unlock.script", unlock), ("baseline.script", baseline)):
        (output / name).write_bytes(value)
    report = {
        "fixture_sha256": digest(raw), "chain_gang": engine, "node_version": node.version if node else None,
        "template": desc, "bundle": manifest, "wasm": abi, "bundle_build_ms": bundle_ms, "samples": samples,
        "bls12_377_compact": {**compact, "compile_ms": build_ms, "hint_ms": hint_ms},
        "bls12_377_baseline": {**baseline_report, "compile_ms": baseline_ms},
        "bls12_381_matched": {**comparison, "compile_ms": build381_ms, "hint_ms": hint381_ms},
        "bls12_377_second_statement": second_statement,
    }
    if budget is not None:
        report["stack_budget"] = budget
    if previous_template is not None:
        previous = replay("377-previous-compact", previous_template[0], unlock, {}, node, samples)
        report["bls12_377_previous_compact"] = {**previous, "compile_ms": previous_build_ms}
    if fp2_kernel != KARATSUBA:
        for name, plan in (("off", ArithmeticPlan(fp2_rules=())), ("auto", ArithmeticPlan(fp2_selection="callsite"))):
            verifier = ForthVerifier(key381, source381, script_era="chronicle", plan=plan)
            diagnostics = {}
            script, elapsed = measured(verifier.lower, fixed381, compact=True, diagnostics=diagnostics)
            result = replay(f"381-fp2-{name}", script, unlock381, controls381, node, samples)
            report[f"bls12_381_fp2_{name}"] = {**result, "compile_ms": elapsed, **diagnostics}
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", required=True, type=Path)
    cli.add_argument("--samples", default=3, type=int)
    cli.add_argument("--miller-kernel", choices=MILLER_KERNELS, default=JACOBIAN)
    cli.add_argument("--fp2-kernel", choices=FP2_KERNELS, default=KARATSUBA)
    stack = cli.add_mutually_exclusive_group()
    stack.add_argument("--stack-schedule", choices=STACK_SCHEDULES, default=COMPACT_STACK)
    stack.add_argument("--max-fixture-stack-bytes", type=int, help="choose the shortest path within this fixture budget")
    cli.add_argument("--node", action="store_true", help="also fund and mine on isolated local BSV regtest")
    args = cli.parse_args()
    if args.samples < 1:
        cli.error("--samples must be positive")
    if args.max_fixture_stack_bytes is not None and args.max_fixture_stack_bytes < 1:
        cli.error("--max-fixture-stack-bytes must be positive")
    node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"]) if args.node else None
    if node and (node.call("getblockcount", []) or node.call("getconnectioncount", [])):
        raise ValueError("the replay requires fresh peerless regtest")
    report = run(args.output, node, args.samples, miller_kernel=args.miller_kernel, fp2_kernel=args.fp2_kernel,
                 stack_schedule=args.stack_schedule, max_fixture_stack_bytes=args.max_fixture_stack_bytes)
    (args.output / "replay.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(args.output / "replay.json")


if __name__ == "__main__":
    main()
