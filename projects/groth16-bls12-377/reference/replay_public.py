"""Replay two ordered gnark statements against one compiled fixed-VK BLS12-377 lock."""

import argparse
from contextlib import contextmanager
from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from build import PROJECT, build_bundle
from replay import FIXTURE, SOURCE, call_legacy_wasm, digest, measured, read_case, replay, replace_limb, transactions
from fourthgraph.benchmark.validation import CONTEXT_PIN, Node, chain_metadata
from fourthgraph.bsv.script import push
from fourthgraph.verification.bls12377.build import (
    HOMOGENEOUS_ZERO_ROUNDS, PUBLIC_BASELINE, PUBLIC_PLANS, compile_public_template, compile_template,
)
from fourthgraph.verification.bls12377.field import AUTO_FP2, Q, R
from fourthgraph.verification.bls12377.template import (
    CLAIM_PACKET_BYTES, FIELD_BYTES, PACKET_BYTES, SCALAR_BYTES, canonical_json, g1, g2,
    encode_limbs, linear_combination, public_proof_packet, read_key,
)
from fourthgraph.workflow.project_contract import ABI as PROJECT_ABI, ProjectContract, checked_file

PUBLIC_SOURCE = PROJECT / "forth/verifier-public.fth"
ARCHIVED_V1 = PROJECT / "versions/v0.6.0/project-abi-v1"
ARCHIVED_FIXTURES = {
    1: FIXTURE,
    5: PROJECT / "versions/v0.5.0/arity-evidence/five-input-fixture.json",
}


def exercise_legacy_wasm(bundle, manifest, descriptor, script, packets, malformed, legacy_lock, previous_public=None):
    binding = {"profile": descriptor["profile"], "template_id": descriptor["template_id"]}
    key = {**binding, "vk_sha256": descriptor["vk_sha256"]}
    spend = {**binding, "lock": script.hex()}
    mutated = script[:-1] + bytes([script[-1] ^ 1])
    calls = {
        "recognize": ("recognize", spend, "Match"),
        "construct": ("construct_lock", key, "Constructed"),
        "wrong_key": ("construct_lock", {**key, "vk_sha256": "00" * 32}, "TemplateMismatch"),
        "wrong_id": ("construct_lock", {**key, "template_id": "00" * 32}, "TemplateMismatch"),
        "mutated_body_same_tag": ("recognize", {**spend, "lock": mutated.hex()}, "TemplateMismatch"),
        "fixed_statement_lock": ("recognize", {"lock": legacy_lock.hex()}, "TemplateMismatch"),
        "assemble_other_lock": ("assemble_unlock", {**spend, "lock": mutated.hex(), "packet": packets["target"].hex()},
                                "TemplateMismatch"),
        "duplicate_binding": ("construct_lock", b'{"profile":"wrong",' + canonical_json(key)[1:], "InvalidRequest"),
    }
    for name, packet in packets.items():
        calls[f"assemble_{name}"] = "assemble_unlock", {**spend, "packet": packet.hex()}, "Assembled"
    for name, packet in malformed.items():
        calls[name] = "assemble_unlock", {**spend, "packet": packet.hex()}, "InvalidWitnessEncoding"
    if previous_public is not None:
        previous_lock, previous_descriptor = previous_public
        calls["previous_fixed_vk_lock"] = "recognize", {"lock": previous_lock.hex()}, "TemplateMismatch"
        calls["previous_fixed_vk_id"] = (
            "construct_lock", {**key, "template_id": previous_descriptor["template_id"]}, "TemplateMismatch",
        )

    report, results = {}, {}
    for label, (export, payload, status) in calls.items():
        response, elapsed = call_legacy_wasm(bundle, manifest, export, payload, status)
        if status in {"Match", "Constructed", "Assembled"} and response.get("template") != descriptor:
            raise ValueError("WASM returned a different compiler descriptor")
        results[label] = response
        report[label] = {"status": status, "wall_ms_including_node_startup": elapsed}

    constructed = bytes.fromhex(results["construct"]["lock"])
    witnesses = {name: bytes.fromhex(results[f"assemble_{name}"]["unlock"]) for name in packets}
    if constructed != script or any(witnesses[name] != push(packet) for name, packet in packets.items()):
        raise ValueError("WASM failed to reproduce the lock or canonical witness bytes")
    return constructed, witnesses, report


def exercise_project_wasm(host, descriptor, script, packets, malformed, controls, node):
    identity = descriptor["profile"] + "@" + descriptor["template_id"]
    lock, build_ms = measured(host.build_lock, identity, {})
    if lock != script:
        raise ValueError("build_lock differs from the compiler output")
    report = {"manifest_sha256": host.digest, "build_lock": {"status": "Built", "wall_ms": build_ms}}

    def check(label, method, request, status):
        result, elapsed = measured(host.call, method, request)
        if result["status"] != status:
            raise ValueError(f"{label} returned {result['status']}, expected {status}")
        report[label] = {"status": status, "wall_ms": elapsed}
        return result

    check("wrong_template_id", "build_lock", {"template": descriptor["profile"] + "@" + "00" * 32,
                                               "params": {}}, "UnknownTemplate")
    check("runtime_vk", "build_lock", {"template": identity, "params": {"vk": "00"}}, "InvalidParameters")
    witnesses, candidates = {}, {}
    for name, packet in packets.items():
        label = "first" if name == "target" else "second"
        candidate = transactions(f"377-v1-{label}", lock, node)
        parent, draft, _, _ = candidate
        candidates[name] = candidate
        request = host.request(parent, draft, 0, "verify")
        check(f"recognize_{name}", "recognize", {"prevout": request["prevout"]}, "Match")
        prep, elapsed = measured(host.prepare, parent, draft, 0, "verify")
        report[f"prepare_{name}"] = {"status": "Prepared", "wall_ms": elapsed, "candidate": prep["candidate"]}
        assemble = {**request, "prepared": prep, "authorizations": [packet.hex()]}
        result = check(f"assemble_{name}", "assemble_unlock", assemble, "Assembled")
        witnesses[name] = bytes.fromhex(result["unlock"])
        if witnesses[name] != push(packet):
            raise ValueError("assemble_unlock changed the canonical witness bytes")
        if name != "target":
            continue
        bad_prevout = {**request["prevout"], "lock": (lock + b"\x61").hex()}
        check("mutated_lock", "recognize", {"prevout": bad_prevout}, "NoMatch")
        check("missing_prevout_amount", "recognize", {"prevout": {**request["prevout"], "amount": None}},
              "MissingContext")
        mutated = host.request(parent, replace(draft, locktime=draft.locktime + 1), 0, "verify")
        check("stale_candidate", "assemble_unlock", {**assemble, "transaction": mutated["transaction"]},
              "CandidateMismatch")
        check("stale_prevout_amount", "assemble_unlock", {**assemble, "prevout": {
            **request["prevout"], "amount": request["prevout"]["amount"] + 1}}, "CandidateMismatch")
        check("wrong_outpoint", "prepare_spend", {**request, "prevout": {
            **request["prevout"], "outpoint": "00" * 36}}, "CandidateMismatch")
        check("extra_authorization", "assemble_unlock", {**assemble, "authorizations": [packet.hex()] * 2},
              "InvalidWitnessEncoding")
        for control, data in malformed.items():
            check(control, "assemble_unlock", {**assemble, "authorizations": [data.hex()]}, "InvalidWitnessEncoding")
        for control, data in controls.items():
            if control in malformed:
                continue
            result = check(control, "assemble_unlock", {**assemble, "authorizations": [data.hex()]}, "Assembled")
            if bytes.fromhex(result["unlock"]) != push(data):
                raise ValueError(f"WASM modified Script control {control}")
    return lock, witnesses, report, candidates


def changed_statements(public):
    statements = {}
    for index, scalar in enumerate(public):
        statements[f"changed_public_slot_{index}"] = (*public[:index], (scalar + 1) % R, *public[index + 1:])
    swap = next((i for i, scalar in enumerate(public) if scalar != public[0]), None)
    if swap is not None:
        reordered = list(public)
        reordered[0], reordered[swap] = reordered[swap], reordered[0]
        statements["reordered_public_inputs"] = tuple(reordered)
    return statements


def bind_control_statement(key, packet, public):
    """Use the correct claim for a changed statement and preserve the original proof and hint."""
    claim = linear_combination(key, public)
    scalars = b"".join(value.to_bytes(SCALAR_BYTES, "little") for value in public)
    return packet[:PACKET_BYTES] + encode_limbs((0, 0) if claim is None else claim) + scalars


def load_approved_bundle(bundle, approved_digest, lock, descriptor, *, abi_v1):
    raw = (bundle / "manifest.json").read_bytes()
    if digest(raw) != approved_digest:
        raise ValueError("bundle manifest does not match the approved SHA-256")
    manifest = json.loads(raw)
    abi = PROJECT_ABI if abi_v1 else descriptor["abi"]
    if manifest["abi"] != abi or manifest["template_id"] != descriptor["template_id"]:
        raise ValueError("bundle ABI or template ID differs from the selected profile")
    if (checked_file(bundle, manifest["script"]).read_bytes() != lock
            or json.loads(checked_file(bundle, manifest["template"]).read_bytes()) != descriptor):
        raise ValueError("bundle lock or descriptor differs from the compiled fixture")
    checked_file(bundle, manifest["module"])
    return manifest


@contextmanager
def archived_profile(arity):
    """Resolve a shipped fixture and package using the release's existing pins."""
    index = json.loads((ARCHIVED_V1 / "index.json").read_bytes())
    profile = index["profiles"][str(arity)]
    fixture = ARCHIVED_FIXTURES[arity]
    receipt_path = checked_file(ARCHIVED_V1, {"file": profile["replay"], "sha256": profile["replay_sha256"]})
    receipt = json.loads(receipt_path.read_bytes())
    template = receipt["template"]
    approved = profile["manifest_sha256"]
    if (index["abi"] != PROJECT_ABI or receipt["bundle"]["abi"] != PROJECT_ABI
            or template["release"] != index["script_release"] or template["public_arity"] != arity
            or template["template_id"] != profile["template_id"] or receipt["wasm"]["manifest_sha256"] != approved
            or receipt["fixture_sha256"] != digest(fixture.read_bytes())):
        raise ValueError("archived profile, receipt and fixture pins disagree")
    archive_path = checked_file(ARCHIVED_V1, {"file": profile["archive"], "sha256": profile["archive_sha256"]})
    with TemporaryDirectory(prefix="bls377-archive-") as directory:
        # Extract only after checking the published archive digest from the checkout.
        with ZipFile(archive_path) as archive:
            archive.extractall(directory)
        bundle = Path(directory)
        manifest = json.loads(checked_file(bundle, {"file": "manifest.json", "sha256": approved}).read_bytes())
        packaged_template = json.loads(checked_file(bundle, manifest["template"]).read_bytes())
        if manifest != receipt["bundle"] or packaged_template != template:
            raise ValueError("archived package differs from the published receipt")
        yield fixture, template["public_plan"], bundle, approved


def run(fixture, output, node, samples, *, plan=PUBLIC_BASELINE, capture=None, abi_v1=True,
        bundle=None, approved_digest=None):
    engine = chain_metadata()
    if engine["commit"] != CONTEXT_PIN:
        raise ValueError(f"replay requires chain-gang pinned to {CONTEXT_PIN}")
    raw = fixture.read_bytes()
    record = json.loads(raw)["bls12_377"]
    key = read_key(canonical_json(record["vk"]))
    wrong_key = read_key(canonical_json(record["other_vk"]))
    cases = {name: read_case(record[name]) for name in ("target", "other_statement", "other_key")}
    first, second = cases["target"][0], cases["other_statement"][0]
    if first == second or cases["other_key"][0] != first or wrong_key == key:
        raise ValueError("fixture must exercise two statements and a second VK for the first statement")
    statement_controls = changed_statements(first)

    packets, packet_ms = {}, {}
    for name in ("target", "other_statement"):
        packets[name], packet_ms[name] = measured(public_proof_packet, key, *cases[name])
    wrong_vk_packet = public_proof_packet(wrong_key, *cases["other_key"])
    a, b = packets.values()
    if a == b:
        raise ValueError("the two statements must produce distinct witnesses")
    (lock, descriptor), compile_ms = measured(compile_public_template, key, PUBLIC_SOURCE, plan=plan)
    previous_public = compile_public_template(key, PUBLIC_SOURCE) if plan != PUBLIC_BASELINE else None
    (legacy_lock, legacy_descriptor), legacy_compile_ms = measured(
        compile_template, key, first, SOURCE, miller_kernel=HOMOGENEOUS_ZERO_ROUNDS, fp2_kernel=AUTO_FP2,
    )
    if legacy_descriptor["template_id"] == descriptor["template_id"] or lock == legacy_lock:
        raise ValueError("the fixed statement and fixed-VK profiles must have distinct locks and IDs")
    if bundle is None:
        bundle = output / "bundle"
        manifest, bundle_ms = measured(build_bundle, bundle, lock, descriptor, abi_v1=abi_v1)
        approved_digest = digest((bundle / "manifest.json").read_bytes())
    else:
        bundle = bundle.resolve()
        manifest = load_approved_bundle(bundle, approved_digest, lock, descriptor, abi_v1=abi_v1)
        bundle_ms = None
        output.mkdir(parents=True, exist_ok=True)
    malformed = {
        "missing_public_scalar": a[:-SCALAR_BYTES],
        "extra_public_scalar": a + bytes(SCALAR_BYTES),
        "public_scalar_at_fr_modulus": a[:CLAIM_PACKET_BYTES] + R.to_bytes(SCALAR_BYTES, "little") + a[CLAIM_PACKET_BYTES + SCALAR_BYTES:],
        "claim_at_fp_modulus": replace_limb(a, PACKET_BYTES // FIELD_BYTES, Q),
        "truncated_packet": a[:-1],
    }
    g2x, g2y = g2(record["g2_outside_subgroup"])
    controls = {
        # Keep the valid claim for the other statement so the mismatch reaches the pairing check.
        "first_proof_with_second_statement": a[:PACKET_BYTES] + b[PACKET_BYTES:],
        "second_proof_with_first_statement": b[:PACKET_BYTES] + a[PACKET_BYTES:],
        "wrong_key_proof_with_correct_claim": wrong_vk_packet[:PACKET_BYTES] + a[PACKET_BYTES:],
        "public_value_with_unmatched_claim": a[:CLAIM_PACKET_BYTES] + b[CLAIM_PACKET_BYTES:],
        "zero_affine_claim": a[:PACKET_BYTES] + bytes(2 * FIELD_BYTES) + a[CLAIM_PACKET_BYTES:],
        "off_curve_g1": bytes(2 * FIELD_BYTES) + a[2 * FIELD_BYTES:],
        "g1_outside_subgroup": encode_limbs(g1(record["g1_outside_subgroup"])) + a[2 * FIELD_BYTES:],
        "g2_outside_subgroup": a[:2 * FIELD_BYTES] + encode_limbs((*g2x, *g2y)) + a[6 * FIELD_BYTES:],
        "zero_hint": a[:8 * FIELD_BYTES] + bytes(12 * FIELD_BYTES) + a[PACKET_BYTES:],
        **{name: bind_control_statement(key, a, public) for name, public in statement_controls.items()},
        **malformed,
    }
    if capture is not None:
        controls.update(
            off_curve_b=a[:2 * FIELD_BYTES] + bytes(4 * FIELD_BYTES) + a[6 * FIELD_BYTES:],
            off_curve_c=a[:6 * FIELD_BYTES] + bytes(2 * FIELD_BYTES) + a[8 * FIELD_BYTES:],
            c_outside_subgroup=(a[:6 * FIELD_BYTES] + encode_limbs(g1(record["g1_outside_subgroup"]))
                                + a[8 * FIELD_BYTES:]),
            proof_coordinate_at_fp_modulus=replace_limb(a, 0, Q),
            changed_residue_hint=replace_limb(a, 8, (int.from_bytes(a[8 * FIELD_BYTES:9 * FIELD_BYTES], "little") + 1) % Q),
        )
    candidates = {}
    if abi_v1:
        host = ProjectContract(bundle / "manifest.json", approved_digest)
        lock, witnesses, wasm, candidates = exercise_project_wasm(host, descriptor, lock, packets, malformed,
                                                                 controls, node)
    else:
        lock, witnesses, wasm = exercise_legacy_wasm(bundle, manifest, descriptor, lock, packets, malformed,
                                                    legacy_lock, previous_public)
    controls = {name: push(packet) for name, packet in controls.items()}
    controls["extra_stack_item"] = b"\x51" + witnesses["target"]
    if capture is not None:
        controls["empty_unlock"] = b""
    one = replay("377-fixed-vk-first", lock, witnesses["target"], controls, node, samples, capture=capture,
                 candidate=candidates.get("target"))
    two = replay("377-fixed-vk-second", lock, witnesses["other_statement"], {}, node, samples, capture=capture,
                 candidate=candidates.get("other_statement"))
    legacy_controls = {"fixed_statement_crossed": push(b[:PACKET_BYTES])} if capture is not None else {}
    legacy = replay("377-fixed-statement", legacy_lock, push(a[:PACKET_BYTES]), legacy_controls,
                    node, samples, capture=capture)
    for name, packet in packets.items():
        (output / f"{name}.packet").write_bytes(packet)
        (output / f"{name}.unlock.script").write_bytes(witnesses[name])
    return {
        "fixture_sha256": digest(raw), "samples": samples, "chain_gang": engine,
        "node_version": node.version if node else None, "template": descriptor, "bundle": manifest,
        "compile_ms": compile_ms, "bundle_build_ms": bundle_ms, "wasm": wasm,
        "approved_manifest_sha256": approved_digest,
        "proof_packet_ms": packet_ms,
        "changed_statements": {name: list(map(str, public)) for name, public in statement_controls.items()},
        "statements": [{"public": list(map(str, signals)), **evidence}
                       for signals, evidence in zip((first, second), (one, two), strict=True)],
        "fixed_statement_comparison": {"template_id": legacy_descriptor["template_id"],
                                       "compile_ms": legacy_compile_ms, **legacy},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--public-plan", choices=PUBLIC_PLANS)
    abi = parser.add_mutually_exclusive_group()
    abi.add_argument("--abi-v1", action="store_true", default=True,
                     help="assemble the actual candidates with the project ABI (default)")
    abi.add_argument("--legacy", action="store_false", dest="abi_v1",
                     help="explicitly replay the historical BLS12-377 reactor")
    package = parser.add_mutually_exclusive_group()
    package.add_argument("--bundle", type=Path, help="use an extracted, approved package without rebuilding WASM")
    package.add_argument("--archived-arity", type=int, choices=ARCHIVED_FIXTURES,
                         help="rebuild the lock and replay a pinned v0.6.0 fixture and its archived v1 WASM")
    parser.add_argument("--approved-manifest-sha256", help="trusted manifest digest for --bundle")
    parser.add_argument("--node", action="store_true", help="fund and mine on an isolated BSV regtest node")
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("--samples must be positive")
    if args.archived_arity and (args.fixture or args.public_plan or args.approved_manifest_sha256 or not args.abi_v1):
        parser.error("--archived-arity fixes the fixture, arithmetic plan and v1 package approval")
    if bool(args.bundle) != bool(args.approved_manifest_sha256):
        parser.error("--bundle and --approved-manifest-sha256 must be supplied together")
    node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"]) if args.node else None
    if node and (node.call("getblockcount", []) or node.call("getconnectioncount", [])):
        raise ValueError("the replay requires fresh peerless regtest")
    if args.archived_arity:
        with archived_profile(args.archived_arity) as (fixture, plan, bundle, approval):
            report = run(fixture, args.output, node, args.samples, plan=plan, bundle=bundle, approved_digest=approval)
    else:
        report = run(args.fixture or FIXTURE, args.output, node, args.samples,
                     plan=args.public_plan or PUBLIC_BASELINE, abi_v1=args.abi_v1, bundle=args.bundle,
                     approved_digest=args.approved_manifest_sha256)
    path = args.output / "replay.json"
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(path)


if __name__ == "__main__":
    main()
