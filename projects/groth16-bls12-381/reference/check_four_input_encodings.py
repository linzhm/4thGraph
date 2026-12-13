"""Check the four-input package wire format using a retained offline replay."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from fourthgraph.bsv.script import push, script_operations
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA
from fourthgraph.bsv.transaction import Transaction
from fourthgraph.compiler.verifier_link import Groth16Link
from fourthgraph.verification.bls12381.field import R
from fourthgraph.verification.bls12381.verifier import (
    fold_msm, input_sources, public_packet, public_signals, read_key, read_proof,
)
from fourthgraph.workflow.project_contract import ProjectContract, checked_file

from four_input_package import (
    AFFINE_BYTES, CONTEXT, FIELD_BYTES, FIXTURE, PROJECT, PROOF_BYTES, PUBLIC_BYTES,
    SOURCES, TEST_LOCK_SHA256, TEST_VK_SHA256, assemble, describe, replay, require, write,
)

BASELINE = PROJECT / "reference/evidence/four-input-v1/four-input-v1-replay.json"


def expect_rejection(message, check, *args):
    try:
        check(*args)
    except ValueError as error:
        require(message in str(error), f"unexpected rejection: {error}")
    else:
        raise ValueError(f"expected rejection: {message}")


def check_scalars(sources):
    upper = (1 << 128) - 1
    limits = (0, upper, 0, upper)
    require(public_packet(sources, limits) == (bytes(16) + b"\xff" * 16) * 2,
            "LE128 endpoint encoding differs")
    require(public_signals(json.dumps([str(R - 1)])) == (R - 1,), "Fr endpoint did not decode")
    for values in (limits[:-1], (*limits, 0)):
        expect_rejection("configured input count", public_packet, sources, values)
    expect_rejection("configured bound", public_packet, sources, (1 << 128, *limits[1:]))
    for value in ("-1", "01", str(R)):
        expect_rejection("noncanonical", public_signals, json.dumps([value]))


def check_key_pin(directory, output, descriptor):
    config_path = directory / "source/link.json"
    require(describe(config_path)["sha256"] == descriptor["configuration_sha256"], "Forth link pin differs")
    config = json.loads(config_path.read_bytes())
    with TemporaryDirectory(dir=output) as work:
        wrong_pin = Path(work) / "link.json"
        write(wrong_pin, {**config, "source": str(config_path.parent / config["source"]),
                          "verification_key": str(config_path.parent / config["verification_key"]),
                          "verification_key_sha256": "00" * 32})
        expect_rejection("verification key SHA256", Groth16Link, wrong_pin)


def check_round_trip(directory, host, sources, row, case):
    name = row["case"]
    entry = row["script_replay"]["request"]
    request = json.loads(checked_file(directory, entry).read_bytes())
    require(request["schema"] == REQUEST_SCHEMA and all(request[k] == v for k, v in CONTEXT.items()),
            f"{name} replay context differs")
    parent_raw, = map(bytes.fromhex, request["parents"])
    spend_raw = bytes.fromhex(request["transaction_hex"])
    parent, spend = Transaction.parse(parent_raw), Transaction.parse(spend_raw)
    draft = spend.with_script(0, b"")
    script_sig = spend.inputs[0].script
    proof_push, public_push = script_operations(script_sig)
    packet = proof_push[-PROOF_BYTES:]
    signals = public_signals(json.dumps(case["public"]))
    public = public_packet(sources, signals)
    decoded = tuple(int.from_bytes(public[i:i + 16], "little") for i in range(0, PUBLIC_BYTES, 16))
    require(len(packet) == PROOF_BYTES and proof_push == push(packet) and public_push == push(public)
            and decoded == signals, f"{name} did not round-trip as canonical ABI v1 pushes")
    proof = read_proof(json.dumps(case["proof"]))
    coordinates = (*proof.a, *proof.b[0], *proof.b[1], *proof.c)
    point_bytes = b"".join(coord.to_bytes(FIELD_BYTES, "little") for coord in coordinates)
    require(packet.startswith(point_bytes), f"{name} proof coordinates differ from the snarkjs JSON")
    rebuilt = assemble(host, parent, draft, packet + public)
    require(draft.with_script(0, rebuilt).serialize() == spend_raw, f"{name} ABI reconstruction differs")
    return parent, draft, packet, signals


def check_package(directory, output):
    baseline = json.loads(BASELINE.read_bytes())
    manifest = directory / "package/manifest.json"
    host = ProjectContract(manifest, baseline["package_manifest_sha256"])
    descriptor = json.loads(checked_file(manifest.parent, host.package["template"]).read_bytes())
    key_file = FIXTURE / "verification-key.json"
    require(
        describe(key_file)["sha256"] == descriptor["verification_key_sha256"] == TEST_VK_SHA256
        and descriptor["public_inputs"] == SOURCES and descriptor["script_sha256"] == TEST_LOCK_SHA256,
        "the approved descriptor differs from the fixed key, public slots or lock",
    )
    sources = input_sources(json.dumps(SOURCES))
    key = read_key(key_file.read_bytes())
    check_scalars(sources)
    check_key_pin(directory, output, descriptor)
    profile = baseline["profile"] + "@" + baseline["template_version"]
    wrong_profile = host.call("build_script_pubkey", {"template": profile + "-other", "params": {}})
    require(wrong_profile["status"] == "UnknownTemplate", "WASM accepted an unapproved template ID")

    cases = json.loads(checked_file(manifest.parent, host.package["fixtures"]).read_bytes())
    first, _ = [check_round_trip(directory, host, sources, row, case)
                for row, case in zip(baseline["spends"], cases, strict=True)]
    parent, draft, packet, signals = first
    public = public_packet(sources, signals)
    prepared = host.prepare(parent, draft, 0, "verify")
    request = host.request(parent, draft, 0, "verify")
    surplus = host.call("build_script_sig", {
        **request, "prepared": prepared, "authorizations": [(packet + public + bytes(16)).hex()],
    })
    require(surplus["status"] == "InvalidWitnessEncoding", "WASM accepted a surplus LE128 slot")

    reordered = (signals[1], signals[0], *signals[2:])
    require(reordered != signals, "reordering control needs distinct first and second slots")
    folded = fold_msm(key, reordered) or (0, 0)
    folded_bytes = b"".join(coord.to_bytes(FIELD_BYTES, "little") for coord in folded)
    reordered_sig = assemble(host, parent, draft,
                             packet[:-AFFINE_BYTES] + folded_bytes + public_packet(sources, reordered))
    rejection = replay(output, "reordered-public-inputs", parent, draft.with_script(0, reordered_sig), "rejected")
    return {
        "baseline_receipt_sha256": sha256(BASELINE.read_bytes()).hexdigest(),
        "package_manifest_sha256": host.digest,
        "verification_key_sha256": TEST_VK_SHA256,
        "template": profile,
        "round_trips": {"case-1": "byte-identical", "case-2": "byte-identical"},
        "host_scalar_codec": {
            "le128_zero_and_max": "accepted", "fr_max": "accepted",
            "negative_leading_zero_and_fr_modulus": "rejected",
            "le128_overflow_short_and_surplus_vectors": "rejected",
        },
        "script_builder_wrong_vk_pin": "rejected",
        "wasm_wrong_template": wrong_profile["status"],
        "wasm_surplus_public_slot": surplus["status"],
        "reordered_public_inputs": rejection,
        "archived_positive_replay": "reused",
        "fresh_proving": "not_run",
        "five_input_wasm": "not_run",
        "node_verifyscript_and_mining": "not_run",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        args.output.mkdir()
        report = check_package(args.replay_dir.resolve(), args.output.resolve())
        path = args.output / "encoding-checks.json"
        write(path, report)
        print(path)
    except (KeyError, OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"four-input encoding checks failed: {error}\n")


if __name__ == "__main__":
    main()
