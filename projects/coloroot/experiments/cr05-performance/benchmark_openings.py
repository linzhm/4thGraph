"""Compare exact CR05 opening encodings using an existing real Groth16 spend."""

import argparse
from hashlib import sha256
import importlib.util
import json
import lzma
import os
from pathlib import Path
from statistics import median
import sys
from time import perf_counter

from fourthgraph.benchmark.validation import CONTEXT_PIN, Node, chain_metadata, chain_verdict
from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import script_operations
from fourthgraph.bsv.transaction import Transaction

from parent_reconstruction import encode_opening
from reconstruct_outputs import reconstruct_ordered_unlock


CHARTER_ENCODER_SHA256 = "af47e31b9ea91e4fa3cf2201479e2cf39464d3957881373a47a3260539ee7970"


def charter_encoder(path):
    """Load the shared Charter experiment at an independently pinned source digest."""
    source = path / "projects/spv-token/recursion/route_a_funding.py"
    if sha256(source.read_bytes()).hexdigest() != CHARTER_ENCODER_SHA256:
        raise ValueError("Charter reconstruction source differs from the comparison pin")
    sys.path.append(str(path.resolve()))
    specification = importlib.util.spec_from_file_location("coloroot_charter_reconstruction", source)
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return lambda data: module.reconstruction_script(data, share_fragments=True)


def load_fixture(path):
    fixture = json.loads(path.read_bytes())
    tx = Transaction.parse(bytes.fromhex(fixture["transaction_hex"]))
    parents = tuple(Transaction.parse(bytes.fromhex(raw)) for raw in fixture["previous_transactions"])
    if tx.txid() != fixture["txid"] or len(tx.inputs) != 3 or len(parents) != 3:
        raise ValueError("expected the signed CR05 1→1 Groth16 fixture")
    prevouts = tuple(parent.outputs[item.vout] for item, parent in zip(tx.inputs, parents, strict=True))
    if any(item.txid != parent.txid_wire() for item, parent in zip(tx.inputs, parents, strict=True)):
        raise ValueError("fixture parent differs from the actual input")
    if not prevouts[0].script.startswith(b"\x4c\xaaCR\x05") or prevouts[-1].value != 0:
        raise ValueError("expected a CR05 token and zero-satoshi verifier")
    return tx, parents


def replace_parent(tx, program):
    fields = tuple(script_operations(tx.inputs[0].script))
    if len(fields) != 8:
        raise ValueError("expected all eight literal CR05 witness fields")
    return b"".join((*fields[:3], program, *fields[4:]))


def timed(action, expected, samples):
    durations = []
    for _ in range(samples):
        started = perf_counter()
        verdict = action()
        durations.append((perf_counter() - started) * 1_000)
        if verdict != expected:
            raise ValueError(f"unexpected validation result {verdict!r}, expected {expected!r}")
    return median(durations)


def unlock_peak(script):
    peak_bytes = peak_items = 0

    def observe(stack, alternate):
        nonlocal peak_bytes, peak_items
        peak_bytes = max(peak_bytes, sum(map(len, stack)) + sum(map(len, alternate)))
        peak_items = max(peak_items, len(stack) + len(alternate))

    evaluate(script, observe_stack=observe)
    return {"payload_bytes": peak_bytes, "stack_items": peak_items}


def benchmark(tx, parents, *, node=None, charter=None, samples=3):
    engine = chain_metadata()
    if engine["commit"] != CONTEXT_PIN:
        raise ValueError(f"expected pinned chain-gang {CONTEXT_PIN}")
    raw_parent = parents[-1].serialize()
    original_stack = evaluate(tx.inputs[0].script)
    if len(original_stack[0]) != 8 or original_stack[0][3] != raw_parent or original_stack[1]:
        raise ValueError("baseline does not carry the exact verifier parent")
    fee = sum(parent.outputs[item.vout].value for item, parent in zip(tx.inputs, parents, strict=True))
    fee -= sum(output.value for output in tx.outputs)
    direct_bytes = sum(len(parent.serialize()) for parent in {item.txid(): item for item in parents}.values())
    variants, raw_variants = {}, {}

    def record(name, candidate, expected=(True, True, True), *, fields=()):
        if candidate.inputs[1:] != tx.inputs[1:] or candidate.with_script(0, tx.inputs[0].script) != tx:
            raise ValueError("experiment altered the signature-bound transaction or another input")
        encoded = candidate.serialize()
        row = {
            "txid": candidate.txid(),
            "wire_bytes": len(encoded),
            "settlement_and_verifier_preparation_bytes": len(encoded) + len(raw_parent),
            "settlement_and_direct_parents_bytes": len(encoded) + direct_bytes,
            "opening_reductions": fields,
            "satoshi_fee": fee,
            "holder_unlock_bytes": len(candidate.inputs[0].script),
            "holder_unlock_peak_estimate": unlock_peak(candidate.inputs[0].script),
            "chain_gang_complete": all(expected),
            "chain_gang_median_ms": timed(lambda: chain_verdict(candidate, parents), all(expected), samples),
        }
        if node:
            row["node_verifyscript"] = expected
            row["node_rpc_median_ms"] = timed(
                lambda: tuple(node.verdicts(candidate, parents, timeout_us=15_000_000)), expected, samples,
            )
        variants[name] = row
        raw_variants[name] = encoded.hex()

    record("literal", tx)
    encoders = {"bounded_parent": encode_opening}
    if charter is not None:
        encoders["charter_parent"] = charter
    programs = {}
    for label, encode in encoders.items():
        program = encode(raw_parent)
        recovered = evaluate(program, [b"pre-existing witness field"])
        if recovered != ([b"pre-existing witness field", raw_parent], []):
            raise ValueError("program does not reconstruct the exact parent with a clean alternate stack")
        script = replace_parent(tx, program)
        if evaluate(script) != original_stack:
            raise ValueError("experimental unlock changes the covenant entry stack")
        programs[label] = program
        record(label, tx.with_script(0, script), fields=("verifier_parent",))
        variants[label]["verifier_parent_program_bytes"] = len(program)
    ordered = reconstruct_ordered_unlock(tx, 0)
    if evaluate(ordered) != original_stack:
        raise ValueError("output reconstruction changes the covenant entry stack")
    record("ordered_outputs", tx.with_script(0, ordered), fields=("ordered_outputs",))
    for label, program in programs.items():
        combined = reconstruct_ordered_unlock(tx, 0, verifier_parent_program=program)
        if evaluate(combined) != original_stack:
            raise ValueError("combined reconstruction changes the covenant entry stack")
        record(label + "_and_outputs", tx.with_script(0, combined), fields=("verifier_parent", "ordered_outputs"))

    bad = bytes((raw_parent[0] ^ 1,)) + raw_parent[1:]
    record("changed_parent_control", tx.with_script(0, replace_parent(tx, encode_opening(bad))),
           (False, True, True), fields=("verifier_parent",))
    return ({"scope": "synthetic CR05 opening encoding with unchanged signatures and real Groth16 proof",
             "samples": samples, "chain_gang": engine, "bsv_node_version": node.version if node else None,
             "verifier_parent_bytes": len(raw_parent), "proof_witness_bytes": len(tx.inputs[-1].script),
             "block_inclusion": "not_run", "variants": variants},
            {"current_transactions": raw_variants, "parents": [parent.serialize().hex() for parent in parents]})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--charter-checkout", type=Path)
    parser.add_argument("--transactions", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--node", action="store_true")
    args = parser.parse_args()
    if args.samples <= 0:
        parser.error("--samples must be positive")
    encoder = charter_encoder(args.charter_checkout) if args.charter_checkout else None
    node = Node(os.environ["REGTEST_URL"], os.environ["REGTEST_COOKIE"]) if args.node else None
    if node and node.call("getconnectioncount", []) != 0:
        parser.error("Script replay requires a peerless regtest node")
    report, wire = benchmark(*load_fixture(args.fixture), node=node, charter=encoder, samples=args.samples)
    if args.transactions:
        with lzma.open(args.transactions, "xt", encoding="utf-8") as destination:
            json.dump(wire, destination, sort_keys=True)
    serialized = json.dumps(report, indent=2) + "\n"
    if args.report:
        args.report.write_text(serialized, encoding="utf-8")
    else:
        print(serialized, end="")


if __name__ == "__main__":
    main()
