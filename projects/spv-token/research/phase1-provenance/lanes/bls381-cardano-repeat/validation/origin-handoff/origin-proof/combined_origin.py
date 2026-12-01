"""Verify one real Origin proof and return either selected historical output in Script."""

from argparse import ArgumentParser
import json
from pathlib import Path
from statistics import median
from time import perf_counter, process_time

from fourthgraph.benchmark.validation import CONTEXT_PIN, chain_metadata
from fourthgraph.bsv.script import asm, push
from fourthgraph.compiler.lowering import compile_word
from fourthgraph.compiler.source import SourceCompiler
from tx_engine import Context, Script

from script_verifier import compile_predicate, export_receipt, proof_arguments, split_scalar
from handoff_output import FIELDS, WORKSPACE, Stack, add_int, calculate_effect, descriptor, emit_handoff
from mimc_effect import effect_script


def assemble(expected, predicate, conserve):
    b = Stack(FIELDS[:-1])
    b.push(expected)
    b.bind("selected")
    emit_handoff(b)
    b.num(2)
    b.num(2)
    for labels in (("in0", "in1"), ("out0", "out1")):
        for label in labels:
            add_int(b, label, 8, 8)
        b.num(0)
        b.num(0)
    b.emit(conserve, 10, 1)
    b.op("OP_VERIFY", 1, 0)
    calculate_effect(b, effect_script())
    # Preserve the checked output state below all proof work on the altstack.
    # Clear the descriptor, leaving only genuine proof fields and derived E.
    b.get("selected_state")
    b.op("OP_TOALTSTACK", 1, 0)
    b.op("OP_TOALTSTACK", 1, 0)
    while b.stack:
        b.drop()
    b.op("OP_FROMALTSTACK", 0)
    return (bytes(b.code) + split_scalar() + predicate
            + asm("OP_VERIFY OP_FROMALTSTACK"))


def execute(lock, witness):
    vm = Context(script=Script(witness), lock_script=Script(lock), tx_version=2)
    if not vm.evaluate(quiet=True) or vm.get_stack().size() != 1 or vm.get_altstack().size() != 0:
        return None
    return bytes(vm.get_stack()[0])


def load_profile(directory, pin, compile_verifier=compile_predicate):
    scalar = (directory / "origin.public").read_bytes()
    assert len(scalar) == 32
    doc = export_receipt(directory / "origin.vk", directory / "origin.proof", directory / "origin.public", pin)
    proof_fields = proof_arguments(doc, int.from_bytes(scalar, "big"))
    predicate = compile_verifier(doc)
    forth = WORKSPACE / "spv-token-flexible-parallel/c/conserve.fth"
    conserve = compile_word(SourceCompiler(forth.read_text(), source_path=forth).words["conserve-four"],
                           "stack", spend_entry=True).script
    return predicate, proof_fields, conserve


def main(directory, pin):
    assert chain_metadata()["commit"] == CONTEXT_PIN
    predicate, proof_fields, conserve = load_profile(directory, pin)
    results = []
    for i in (0, 1):
        tx, fields = descriptor(i, directory)
        lock = assemble(fields[-1], predicate, conserve)
        def pack(given):
            return proof_fields + b"".join(map(push, given[:-1]))

        cpu, wall = [], []
        for _ in range(3):
            c, t = process_time(), perf_counter()
            result = execute(lock, pack(fields))
            cpu.append(process_time()-c)
            wall.append(perf_counter()-t)
            assert result == fields[6 + i], i
        bad_in0 = fields[4][:8] + b"\x1a" + fields[4][9:]
        bad_in1 = fields[5][:8] + b"\x2b" + fields[5][9:]
        stale = (*fields[:4], bad_in0, bad_in1, *fields[6:])
        nonconserving = (*fields[:4], bad_in0, *fields[5:])
        false_producer = (fields[0], b"\0" + fields[1][1:], *fields[2:])
        assert execute(lock, pack(stale)) is None
        assert execute(lock, pack(nonconserving)) is None
        assert execute(lock, pack(false_producer)) is None
        assert execute(assemble(fields[-1][:-4] + b"\x02\0\0\0", predicate, conserve), pack(fields)) is None
        results.append({"outpoint": f"{tx.txid()}:{i}", "units": int.from_bytes(result[8:16], "little"),
                        "script_bytes": len(lock), "witness_bytes": len(pack(fields)),
                        "median_verify_cpu_s": median(cpu), "median_verify_wall_s": median(wall)})
    return {"scope": "fixed historical recipient outpoint, genuine Origin pairing in pinned Script VM; no new node admission",
            "pin": pin, "chain_gang": CONTEXT_PIN, "verifier_predicate_bytes": len(predicate), "forth_conserve_bytes": len(conserve),
            "proof_witness_pushes_bytes": len(proof_fields), "both_vouts": results,
            "negative_controls": ["changed_inputs_while_preserving_total_and_proof", "sum_mismatch", "changed_opaque_unlock", "invalid_vout"]}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=Path(__file__).resolve().parent / "results")
    parser.add_argument("--vk-pin", required=True)
    args = parser.parse_args()
    print(json.dumps(main(args.results, args.vk_pin), indent=2))
