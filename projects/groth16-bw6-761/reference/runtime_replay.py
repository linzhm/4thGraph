"""Check one exact runtime-input lock across independently proved statements."""

import argparse
import json
import os
from pathlib import Path
from statistics import median
import subprocess
from time import perf_counter_ns

from build import ABI, PROFILE, PROJECT, RUNTIME_PROFILE, canonical, digest
from fourthgraph.benchmark.validation import (
    ACTIVATION_HEIGHT, CONTEXT_PIN, SPEND_HEIGHT, UTXO_HEIGHT, Node, chain_metadata, stack_profile,
)
from fourthgraph.bsv.script import push
from replay import DEFAULT_FIXTURES, chain_check, check, make_transactions, mutate_coordinate, read_json


def replay(bundle, fixtures, nodejs, bsv_node, samples, fixed):
    descriptor = read_json(bundle / "descriptor.json")
    check("profile", (descriptor["abi"], descriptor["profile"]), (ABI, RUNTIME_PROFILE))
    lock = (bundle / "template.script").read_bytes()
    lock_hex = lock.hex()
    template_id = descriptor["template_id"]
    semantics = {k: v for k, v in descriptor.items() if k not in ("template_id", "script_sha256", "script_bytes")}
    check("descriptor commitment", digest(canonical(semantics)), template_id)
    check("Script commitment", (digest(lock), len(lock)), (descriptor["script_sha256"], descriptor["script_bytes"]))
    check("Forth template prefix", lock[:34], push(bytes.fromhex(template_id)) + b"\x75")
    check("Forth core hash", digest(lock[34:]), descriptor["core_sha256"])
    check("canonical inputs", descriptor["public_input_order"], ["signal_0"])
    module = bundle / "verifier.wasm"
    module_hash = digest(module.read_bytes())
    calls = {}

    def invoke(name, op, status, **fields):
        request = {"profile": RUNTIME_PROFILE, "template_id": template_id, **fields}
        result = subprocess.run([nodejs, "--no-warnings", str(PROJECT / "contract/invoke.mjs"),
                                 str(module), module_hash, op], input=canonical(request),
                                check=True, capture_output=True)
        response = json.loads(result.stdout)
        check(f"WASM {name}", response["status"], status)
        if status in {"Match", "Constructed", "Assembled"}:
            check(f"WASM {name} ID", response["template_id"], template_id)
        calls[name] = status
        return response

    proofs = {name: bytes.fromhex(raw) for name, raw in read_json(fixtures / "proofs.json").items()}
    specs = {name: read_json(fixtures / f"{name}.json") for name in ("public-9", "public-16", "other-vk")}
    for name in ("public-9", "public-16"):
        check("same verification key", specs[name]["verification_key"], descriptor["verification_key"])
    check("other key differs", specs["other-vk"]["verification_key"] == descriptor["verification_key"], False)
    public = {name: bytes.fromhex(specs[name]["public_input"])[::-1] for name in ("public-9", "public-16")}
    chain = chain_metadata()
    check("chain-gang pin", chain["commit"], CONTEXT_PIN)
    evidence = {}

    def record(name, code, unlocking, expected, *, funding=None):
        parent, spend = make_transactions(code, unlocking, funding or bytes.fromhex(digest(name.encode())))
        error = chain_check(parent, spend)
        check(f"{name} chain-gang {error!r}", error is None, expected)
        node_ok = None
        if bsv_node:
            node_ok, = bsv_node.verdicts(spend, [parent], timeout_us=8_000_000)
            check(f"{name} BSV Node verifyscript", node_ok, expected)
        evidence[name] = {
            "chain_gang": error is None, "bsv_node_verifyscript": node_ok, "parent_txid": parent.txid(),
            "spend_txid": spend.txid(), "lock_sha256": digest(code), "unlock_sha256": digest(unlocking),
        }
        return parent, spend

    def assemble(name, scalar, proof):
        response = invoke(name, "assemble_unlock", "Assembled", lock=lock_hex,
                          public_input=scalar.hex(), proof=proof.hex())
        unlocking = bytes.fromhex(response["unlock"])
        check("canonical concatenated push", (unlocking, response["public_input"]), (push(scalar + proof), scalar.hex()))
        return unlocking

    positives = {}
    unlocks = {}
    for name in public:
        result = invoke(f"construct/{name}", "construct_lock", "Constructed")
        check("same constructed Script", result["lock"], lock_hex)
        invoke(f"recognize/{name}", "recognize", "Match", lock=result["lock"])
        unlocks[name] = assemble(f"assemble/{name}", public[name], proofs[name])
        positives[name] = record(name, lock, unlocks[name], True)
    check("distinct funding outputs", positives["public-9"][0].txid() != positives["public-16"][0].txid(), True)
    check("distinct witnesses", unlocks["public-9"] != unlocks["public-16"], True)
    for name, expected_scalar in (("public-0", 0), ("public-top-bit", 1 << 376)):
        if name in proofs:
            spec = read_json(fixtures / f"{name}.json")
            check(f"same boundary verification key {name}", spec["verification_key"], descriptor["verification_key"])
            check(f"boundary scalar {name}", int(spec["public_input"], 16), expected_scalar)
            record(name, lock, assemble(name, expected_scalar.to_bytes(48, "little"), proofs[name]), True)
    for scalar, proof in (("public-9", "public-16"), ("public-16", "public-9"), ("public-9", "other-vk"),
                          ("public-9", "wrong-c")):
        name = f"{scalar}-with-{proof}"
        record(name, lock, assemble(name, public[scalar], proofs[proof]), False)

    probe = proofs["public-9"]
    scalar = public["public-9"]
    scalar_modulus = int(descriptor["scalar_field_modulus"], 16)
    for name, malformed in {
        "missing-input": b"", "two-inputs": scalar + public["public-16"], "short-input": scalar[:-1],
        "modulus-as-scalar": scalar_modulus.to_bytes(48, "little"),
        "sign-bit-as-scalar": (1 << 383).to_bytes(48, "little"),
    }.items():
        invoke(name, "assemble_unlock", "InvalidPublicInputEncoding", lock=lock_hex,
               public_input=malformed.hex(), proof=probe.hex())
        record(name, lock, push(malformed + probe), False)
    invoke("uppercase-input", "assemble_unlock", "InvalidPublicInputEncoding", lock=lock_hex,
           public_input=(10).to_bytes(48, "little").hex().upper(), proof=probe.hex())
    invoke("runtime-vk", "assemble_unlock", "InvalidRequest", lock=lock_hex,
           public_input=scalar.hex(), proof=probe.hex(), verification_key=specs["other-vk"]["verification_key"])
    invoke("wrong-profile", "recognize", "UnsupportedProfile", lock=lock_hex, profile=PROFILE)
    invoke("wrong-id", "construct_lock", "NoMatch", template_id="00" * 32)
    invoke("statement-at-construction", "construct_lock", "InvalidRequest", public_input=scalar.hex())
    for name, replacement in (("mutated-core", (lock[:-1] + b"\x00").hex()),
                              ("mutated-id", (lock[:1] + bytes((lock[1] ^ 1,)) + lock[2:]).hex()),
                              ("extended-lock", lock_hex + "75")):
        invoke(name, "recognize", "NoMatch", lock=replacement)
    invoke("assemble-mutated-lock", "assemble_unlock", "NoMatch", lock=lock_hex + "75",
           public_input=scalar.hex(), proof=probe.hex())
    record("extra-stack-item", lock, b"\x00" + unlocks["public-9"], False)
    record("empty-unlock", lock, b"", False)
    check("current profile full depth", len(unlocks["public-9"]), 627)

    base_modulus = int(descriptor["base_field_modulus"], 16)
    out_of_range = mutate_coordinate(probe, 0, base_modulus)
    invoke("proof-coordinate-equals-p", "assemble_unlock", "InvalidProofEncoding", lock=lock_hex,
           public_input=scalar.hex(), proof=out_of_range.hex())
    record("proof-coordinate-equals-p", lock, push(scalar + out_of_range), False)
    for name, malformed in (("g1-order-two", mutate_coordinate(mutate_coordinate(probe, 0, 1), 1, 0)),
                            ("g2-order-three", mutate_coordinate(mutate_coordinate(probe, 2, 0), 3, 2))):
        record(name, lock, assemble(name, scalar, malformed), False)
    # These on-range scalars exercise both ends of the runtime multiplication.
    for name, value in (("zero-statement", 0), ("r-minus-one-statement", scalar_modulus - 1)):
        record(name, lock, assemble(name, value.to_bytes(48, "little"), probe), False)

    timed = {"runtime-9": positives["public-9"], "runtime-16": positives["public-16"]}
    if fixed:
        old = read_json(fixed / "descriptor.json")
        check("legacy fixed profile", old["profile"], PROFILE)
        check("legacy comparison VK", old["verification_key"], descriptor["verification_key"])
        legacy_lock = (fixed / "template.script").read_bytes()
        invoke("recognize-legacy-lock", "recognize", "NoMatch", lock=legacy_lock.hex())
        timed["fixed-9"] = record("legacy-fixed-9", legacy_lock, push(probe), True)
        record("legacy-fixed-16-rejected", legacy_lock, push(proofs["public-16"]), False)

    durations = {name: [] for name in timed}
    for i in range(samples):
        for name in timed if i % 2 == 0 else reversed(timed):
            start = perf_counter_ns()
            verdict = chain_check(*timed[name])
            durations[name].append(round((perf_counter_ns() - start) / 1_000_000, 3))
            check(f"timed {name}", verdict, None)
    costs = {}
    for name, (parent, spend) in timed.items():
        locking, unlocking = parent.outputs[0].script, spend.inputs[0].script
        costs[name] = {
            "lock_bytes": len(locking), "unlock_bytes": len(unlocking),
            "parent_and_spend_bytes": len(parent.serialize()) + len(spend.serialize()),
            "chain_gang_median_ms": median(durations[name]), "chain_gang_samples_ms": durations[name],
            "stack": stack_profile(locking, unlocking),
        }
    return {
        "template_id": template_id, "lock_sha256": digest(lock), "wasm_sha256": module_hash,
        "wasm_bytes": module.stat().st_size, "wasm": calls, "transactions": evidence, "costs": costs,
        "chain_gang": chain, "bsv_node_verifyscript_version": bsv_node.version if bsv_node else None,
        "heights": {"chronicle_activation": ACTIVATION_HEIGHT, "utxo": UTXO_HEIGHT, "spend": SPEND_HEIGHT},
        "note": "Synthetic parent and spend pairs, checked by chain-gang and the BSV Node verifyscript RPC.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    parser.add_argument("--fixed", type=Path)
    parser.add_argument("--node", default="node")
    parser.add_argument("--samples", type=int, default=7)
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("--samples must be positive")
    bsv_node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"]) if "REGTEST_COOKIE" in os.environ else None
    print(canonical(replay(args.bundle, args.fixtures, args.node, bsv_node, args.samples, args.fixed)).decode())
