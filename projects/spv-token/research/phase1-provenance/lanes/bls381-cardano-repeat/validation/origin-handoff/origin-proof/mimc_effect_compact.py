"""Size/latency alternatives for the 41-element Origin MiMC Script.

effect_script() is a drop-in fragment for mimc_effect.effect_script(). The
actual domain tag must equal its unique canonical ScriptNum before taking the
precomputed first compression state. Every other element still runs 111
rounds with the same field and pinned constants.
"""

import argparse
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from time import perf_counter_ns, process_time_ns

from fourthgraph.bsv.script import asm, number, push
from mimc_effect import (
    COUNT, ENGINE, FR, ROUND_COUNT, TAG,
    effect_script as original_script, effect_value, effect_witness, effect_words, round_constants,
)


def _tag_state(constants):
    x = TAG
    for c in constants:
        x = pow(x + c, 5, FR)
    return (x + TAG) % FR


@lru_cache
def effect_script(reduce_every=2):
    """Consume 41 canonical ScriptNums and leave E. Both lower stacks survive.

    Modular reduction can be delayed across 1, 2, or 3 rounds. Every addition
    and multiplication is in ordinary integers until the next reduction. The
    per-word feed-forward always reduces before advancing to the next word.
    """
    if type(reduce_every) is not int or reduce_every not in (1, 2, 3):
        raise ValueError("unsupported reduction interval")
    constants = round_constants()
    # Push just the 40 variable words onto the alt stack, exposing the tag.
    # Byte equality with number(TAG) also preserves canonical numeric framing.
    chunks = [asm("OP_TOALTSTACK") * (COUNT - 1), number(TAG), asm("OP_EQUALVERIFY")]
    chunks.extend(number(c) for c in constants)
    chunks.append(number(FR) + number(_tag_state(constants)))
    # Fr < 2^255. The first base is < 3*Fr < 2^257. After a fifth power
    # the next base is < 2^1286, so wide powers in k=2 are < 2^6430.
    # One further round is < 2^32155. The VM tested below accepts both.
    add_fifth = asm("OP_ADD OP_OVER OP_ADD OP_DUP OP_DUP OP_MUL OP_DUP OP_MUL OP_MUL")
    reduce = asm("OP_3 OP_PICK OP_MOD")
    permutation = b"".join(
        number(4 + len(constants) - 1 - i) + asm("OP_PICK") + add_fifth
        + (reduce if (i + 1) % reduce_every == 0 and i + 1 < ROUND_COUNT else b"")
        for i in range(ROUND_COUNT)
    )
    # [constants..., R, h, m] -> require minimal 0 <= m < R. Adjacent
    # inequalities are handled by a single OP_WITHIN on copies of m, 0, R.
    require_element = asm("OP_FROMALTSTACK OP_DUP OP_DUP OP_BIN2NUM OP_EQUALVERIFY"
                          " OP_DUP OP_0 OP_4 OP_PICK OP_WITHIN OP_VERIFY OP_SWAP OP_OVER")
    compress = require_element + permutation + asm("OP_SWAP OP_DUP OP_ADD OP_ADD OP_ADD OP_OVER OP_MOD")
    chunks.append(compress * (COUNT - 1))
    chunks.append(asm("OP_TOALTSTACK") + asm("OP_2DROP") * ((len(constants) + 1) // 2)
                  + asm("OP_FROMALTSTACK"))
    return b"".join(chunks)


def _measure(opening, expected, samples):
    from fourthgraph.benchmark.validation import chain_metadata
    from tx_engine import Context, Script

    if chain_metadata()["commit"] != ENGINE:
        raise ValueError("unexpected chain-gang")
    base = effect_words(opening)
    if effect_value(base) != expected:
        raise ValueError("unexpected public Origin scalar")
    cases = {
        "native": base,
        "changed_output_quantity": [*base[:-6], base[-6] + 1, *base[-5:]],
        "zero_variable_fields": [TAG] + [0] * 40,
        "maximum_variable_fields": [TAG] + [FR - 1] * 40,
        "mixed_variable_fields": [TAG] + [0 if i % 3 == 0 else FR - 1 if i % 3 == 1 else i for i in range(40)],
    }
    expected_cases = {key: effect_value(words) for key, words in cases.items()}
    def execute(lock, witness, expected_value):
        prefix = push(b"alt") + asm("OP_TOALTSTACK")
        suffix = (asm("OP_DROP") if expected_value is None else number(expected_value) + asm("OP_NUMEQUALVERIFY"))
        suffix += push(b"main") + asm("OP_EQUALVERIFY OP_FROMALTSTACK") + push(b"alt") + asm("OP_EQUAL")
        vm = Context(script=Script(push(b"main") + witness), lock_script=Script(prefix + lock + suffix), tx_version=2)
        return bool(vm.evaluate(quiet=True) and vm.get_stack().size() == 1 and vm.get_altstack().size() == 0)

    variants = {"original": original_script(), **{f"reduce_every_{k}": effect_script(k) for k in (1, 2, 3)}}
    controls = {
        "wrong_domain": effect_witness([TAG + 1, *base[1:]]),
        "value_equal_to_Fr": effect_witness([*base[:-1], FR]),
        "negative_field": effect_witness([*base[:-1], -1]),
        "noncanonical_zero": b"".join(number(w) for w in base[:-1]) + push(b"\0"),
        "noncanonical_tag": push(TAG.to_bytes(26, "little")) + b"".join(number(w) for w in base[1:]),
    }
    out = {}
    native = effect_witness(base)
    for name, lock in variants.items():
        for key, words in cases.items():
            assert execute(lock, effect_witness(words), expected_cases[key]), (name, key)
        assert not execute(lock, effect_witness(cases["changed_output_quantity"]), expected)
        for key, witness in controls.items():
            assert not execute(lock, witness, None), (name, key)
        cpu, wall = [], []
        for _ in range(samples):
            w, c = perf_counter_ns(), process_time_ns()
            assert execute(lock, native, expected)
            wall.append((perf_counter_ns() - w) / 1e6)
            cpu.append((process_time_ns() - c) / 1e6)
        out[name] = {"script_bytes": len(lock), "sha256": sha256(lock).hexdigest(),
                     "median_cpu_ms": median(cpu), "median_wall_ms": median(wall)}
    return {"chain_gang": ENGINE, "positive_cases": list(cases), "negative_cases": list(controls) + ["crossed_E"],
            "expected_E": str(expected), "new_E_for_changed_output": str(expected_cases["changed_output_quantity"]),
            "witness_bytes": len(native), "samples_per_variant": samples, "variants": out,
            "scope": "MiMC component only; identical witness ABI and lower-stack preservation"}


if __name__ == "__main__":
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--opening", type=Path, default=here / "results/opening.json")
    ap.add_argument("--reference", type=Path, default=here / "results/measured.json")
    ap.add_argument("--samples", type=int, default=7)
    args = ap.parse_args()
    if args.samples < 1:
        ap.error("--samples must be positive")
    print(json.dumps(_measure(json.loads(args.opening.read_bytes()),
                              int(json.loads(args.reference.read_bytes())["scalar"]), args.samples), indent=2))
