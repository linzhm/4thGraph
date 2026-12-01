"""BLS12-381 Fr MiMC commitment used in the two-parent Origin circuit.

effect_script() consumes 41 minimal, unsigned ScriptNum items, pushed in
effect_words() order, and returns the hash as a minimal positive ScriptNum
(zero is empty). Lower main-stack and existing alternate-stack items survive.
The caller supplies the authenticated effect fields and binds the result to
the proof verifier's public scalar. This component has no transaction context.
"""

import argparse
import ast
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
from statistics import median
from time import perf_counter_ns, process_time_ns

from fourthgraph.bsv.script import asm, number, push


FR = int("73eda753299d7d483339d80809a1d80553bda402fffe5bfeffffffff00000001", 16)
TAG = int.from_bytes(b"4GL1/BLS381/origin-2x2/v1", "big")
COUNT = 41
ROUND_COUNT = 111
ROUND_TABLE_SHA256 = "38e9a4b232f2c235c901da552de522de32f5efe2130c75087d1310b57c66a879"
GNARK_CRYPTO = "v0.22.1-0.20261109214502-1b28c4e97311"
ENGINE = "74676b9c002c452e7f21a9ed9265f4972bef03f6"
HERE = Path(__file__).resolve().parent


@lru_cache
def round_constants():
    # Reuse the published BLS381 table ONLY. Its short transcript's 31-byte
    # chunking and truncated output are different from this full field hash.
    requested = os.environ.get("SPV_MIMC_ROUNDS")
    candidates = [Path(requested)] if requested else [
        Path("/workspace/4thGraph-spv-bls381-cardano-repeat/projects/groth16/reference/bsb22_short_mimc.py"),
        Path("/tmp/4thgraph-archive-148/projects/groth16/reference/bsb22_short_mimc.py"),
    ]
    source = next((p for p in candidates if p.is_file()), None)
    if source is None:
        raise FileNotFoundError("set SPV_MIMC_ROUNDS to the archived bsb22_short_mimc.py")
    stmt = next(stmt for stmt in ast.parse(source.read_bytes()).body if isinstance(stmt, ast.Assign)
                and isinstance(stmt.targets[0], ast.Name) and stmt.targets[0].id == "ROUNDS")
    constants = ast.literal_eval(stmt.value)
    if len(constants) != ROUND_COUNT or not all(type(c) is int and 0 <= c < FR for c in constants):
        raise ValueError("invalid BLS381 round table")
    if sha256(b"".join(c.to_bytes(32, "big") for c in constants)).hexdigest() != ROUND_TABLE_SHA256:
        raise ValueError("unexpected BLS381 round constants")
    return tuple(constants)


def effect_words(opening):
    """Each txid/asset/key limb in the opening has already decoded wire LE128."""
    ctx, vin, vout = opening["Context"], opening["Inputs"], opening["Outputs"]
    if len(ctx) != 4 or len(vin) != 2 or len(vout) != 2:
        raise ValueError("expected a 4-field context and two input and output rows")
    if any(len(row) != 10 for row in vin) or any(len(row) != 8 for row in vout):
        raise ValueError("wrong Origin row width")
    return [TAG, *map(int, (*ctx, *vin[0], *vin[1], *vout[0], *vout[1]))]


def effect_witness(words):
    if len(words) != COUNT:
        raise ValueError("expected exactly 41 Origin field elements")
    return b"".join(number(word) for word in words)


def effect_value(words):
    """Independent ordinary integer implementation of gnark's field hash."""
    if len(words) != COUNT or words[0] != TAG or any(type(w) is not int or not 0 <= w < FR for w in words):
        raise ValueError("noncanonical Origin opening")
    state = 0
    for msg in words:
        x = msg
        for constant in round_constants():
            x = pow(x + state + constant, 5, FR)
        state = (x + 2 * state + msg) % FR
    return state


@lru_cache
def effect_script():
    """Return a stack fragment. All round constants enter its lock once."""
    constants = round_constants()
    chunks = [asm("OP_TOALTSTACK") * COUNT]
    chunks.extend(number(c) for c in constants)
    # Main stack: [lower..., c0 ... c110, Fr, h]. Alt: [..., m40 ... m0].
    chunks.append(number(FR) + number(0))
    # Inside each iteration the main stack ends in: Fr, msg, h, x.
    # Numeric products may be wider than Fr. OP_MOD reduces each round.
    round_body = asm("OP_ADD OP_OVER OP_ADD OP_DUP OP_DUP OP_MUL OP_DUP OP_MUL OP_MUL OP_3 OP_PICK OP_MOD")
    permutation = b"".join(number(4 + len(constants) - 1 - i) + asm("OP_PICK") + round_body
                           for i in range(len(constants)))
    for i in range(COUNT):
        # Normalize *a copy* then compare the original bytes. The public ABI
        # has one unsigned ScriptNum representation for each field element.
        chunks.append(asm("OP_FROMALTSTACK OP_DUP OP_DUP OP_BIN2NUM OP_EQUALVERIFY"
                          " OP_DUP OP_0 OP_GREATERTHANOREQUAL OP_VERIFY"
                          " OP_DUP OP_3 OP_PICK OP_LESSTHAN OP_VERIFY"))
        if i == 0:
            chunks.append(asm("OP_DUP") + number(TAG) + asm("OP_EQUALVERIFY"))
        chunks.append(asm("OP_SWAP OP_OVER") + permutation)
        # feed-forward = E_h(msg) + h + msg, with E_h(msg) = x + h
        chunks.append(asm("OP_SWAP OP_DUP OP_ADD OP_ADD OP_ADD OP_OVER OP_MOD"))
    chunks.append(asm("OP_TOALTSTACK") + asm("OP_2DROP") * ((len(constants) + 1) // 2)
                  + asm("OP_FROMALTSTACK"))
    return b"".join(chunks)


def _bench(opening_path, reference_path, samples):
    from fourthgraph.benchmark.validation import chain_metadata
    from tx_engine import Context, Script

    if chain_metadata()["commit"] != ENGINE:
        raise ValueError("unexpected chain-gang revision")
    words = effect_words(json.loads(opening_path.read_bytes()))
    expected = int(json.loads(reference_path.read_bytes())["scalar"])
    if effect_value(words) != expected:
        raise ValueError("host MiMC differs from the Origin circuit native public scalar")
    script = effect_script()
    # Lower main item and pre-existing alt item must both survive the
    # component. The suffix checks them after consuming the returned scalar.
    prefix = push(b"alt sentinel") + asm("OP_TOALTSTACK")
    suffix = (number(expected) + asm("OP_NUMEQUALVERIFY") + push(b"main sentinel") + asm("OP_EQUALVERIFY")
              + asm("OP_FROMALTSTACK") + push(b"alt sentinel") + asm("OP_EQUAL"))

    def evaluate(witness, tail=suffix):
        candidate = Context(script=Script(push(b"main sentinel") + witness),
                            lock_script=Script(prefix + script + tail), tx_version=2)
        return bool(candidate.evaluate(quiet=True) and candidate.get_stack().size() == 1
                    and candidate.get_altstack().size() == 0)

    witness = effect_witness(words)
    assert evaluate(witness)
    cpu, wall = [], []
    for _ in range(samples):
        w, c = perf_counter_ns(), process_time_ns()
        assert evaluate(witness)
        wall.append((perf_counter_ns() - w) / 1e6)
        cpu.append((process_time_ns() - c) / 1e6)
    altered = list(words)
    altered[-6] += 1   # output[1].quantity in the fixed 8-word row
    changed = effect_value(altered)
    assert changed != expected
    assert not evaluate(effect_witness(altered))
    bound_changed = (number(changed) + asm("OP_NUMEQUALVERIFY") + push(b"main sentinel") + asm("OP_EQUALVERIFY")
                     + asm("OP_FROMALTSTACK") + push(b"alt sentinel") + asm("OP_EQUAL"))
    assert evaluate(effect_witness(altered), bound_changed)
    # Observe structural rejection without an expected E comparison: a valid
    # field list is free to open any E in this positive control.
    any_scalar = (asm("OP_DROP") + push(b"main sentinel") + asm("OP_EQUALVERIFY")
                  + asm("OP_FROMALTSTACK") + push(b"alt sentinel") + asm("OP_EQUAL"))
    assert evaluate(effect_witness(altered), any_scalar)
    flags = {}
    for name, index, new in (("wrong_domain", 0, TAG + 1), ("field_equal_to_Fr", -1, FR),
                             ("negative_field", -1, -1)):
        fields = words.copy()
        fields[index] = new
        flags[name] = not evaluate(effect_witness(fields), any_scalar)
    nonminimal = b"".join(number(n) for n in words[:-1])
    last = words[-1].to_bytes((words[-1].bit_length() + 15) // 8 + 1, "little")
    flags["nonminimal_numeric_input"] = not evaluate(nonminimal + push(last), any_scalar)
    assert all(flags.values())
    return {"curve_field": "BLS12-381 Fr", "gnark_crypto": GNARK_CRYPTO,
            "rounds": ROUND_COUNT, "word_count": COUNT, "round_constants_be32_sha256": ROUND_TABLE_SHA256,
            "chain_gang": ENGINE, "script_bytes": len(script), "script_sha256": sha256(script).hexdigest(),
            "structured_witness_bytes": len(witness), "native_expected_scalar": str(expected),
            "output_1_quantity_altered_scalar": str(changed), "altered_accepted_against_original": False,
            "altered_accepted_against_own_commitment": True, "canonical_input_rejections": flags,
            "lower_main_and_alt_preserved": True, "samples": samples,
            "chain_gang_median_process_ms": median(cpu), "chain_gang_median_wall_ms": median(wall),
            "scope": "Full 41-word MiMC in Script, comparing with native Origin. Transaction authentication and proof verification are external."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--opening", type=Path, default=HERE / "results/opening.json")
    parser.add_argument("--reference", type=Path, default=HERE / "results/measured.json")
    parser.add_argument("--samples", type=int, default=7)
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("--samples must be positive")
    print(json.dumps(_bench(args.opening, args.reference, args.samples), indent=2))
