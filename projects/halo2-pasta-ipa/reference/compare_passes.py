"""Reproduce the recorded Halo2 lowerings with the checked-in neutral fixtures."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from statistics import median
from time import perf_counter_ns

from fourthgraph.bsv.script import asm, number, push

import blake2b_script
from halo2 import P, scalar
from matrix import ERAS, EVIDENCE, FIXTURES, replay
import script
from verify import chain_gang_accepts, read_fixture, require_verdict, script_accepts, synthetic_transactions


@dataclass(frozen=True)
class Plan:
    width: int = 4
    unit: bool = False
    compact_copy: bool = False
    batches: int = 1
    byte_rotations: bool = True


PLANS = {
    "before-byte-rotations": Plan(byte_rotations=False),
    "baseline": Plan(),
    "width3": Plan(width=3),
    "width5": Plan(width=5),
    "unit": Plan(unit=True),
    "copy": Plan(compact_copy=True),
    "batch2": Plan(batches=2),
    "batch3": Plan(batches=3),
    "unit-copy": Plan(unit=True, compact_copy=True),
    "unit-copy-width3": Plan(width=3, unit=True, compact_copy=True),
    "unit-copy-width5": Plan(width=5, unit=True, compact_copy=True),
    "unit-copy-batch2": Plan(unit=True, compact_copy=True, batches=2),
    "unit-copy-batch3": Plan(unit=True, compact_copy=True, batches=3),
}
PREFERRED = "unit-copy"
LOW_STACK = "unit-copy-batch3"


def change_once(source, old, new):
    if source.count(old) != 1:
        raise AssertionError(f"historical lowering anchor changed: {old!r}")
    return source.replace(old, new, 1)


def compiler_namespace(module, source):
    # Mirror the exact historical lowering in memory. The supported build CLI uses
    # its own unmodified compiler module and has no variant-selection interface.
    namespace = vars(module).copy()
    exec(compile(source, module.__file__, "exec"), namespace)
    return namespace


def batched_fragment(group, forth, count, plan):
    radix = 1 << plan.width
    record_size = 1 + 3 * (radix - 1)
    add = forth.emit("halo2-pallas-add", b"")
    mixed_add = forth.emit("halo2-pallas-mixed-add", b"")
    park = asm("OP_TOALTSTACK") * 3
    restore = asm("OP_FROMALTSTACK") * 3
    field_below_xyz = number(P) + asm("OP_3 OP_ROLL") * 3
    remove_field = asm("OP_3 OP_ROLL OP_DROP")
    share, remainder = divmod(count, plan.batches)
    body = bytearray()
    for i in range(plan.batches):
        rows = share + (i < remainder)
        body.extend(group(forth, rows, width=plan.width))
        # Drop each completed table while preserving its partial sum.
        slots = rows * record_size + 1
        body.extend(park + asm("OP_2DROP") * (slots // 2) + asm("OP_DROP") * (slots % 2) + restore)
        if i:
            body.extend(field_below_xyz + restore + add + remove_field)
        if i < plan.batches - 1:
            body.extend(park)
    if plan.unit:
        body.extend(field_below_xyz + asm("OP_5 OP_ROLL") * 2 + mixed_add + remove_field)
    body.extend(asm("OP_0 OP_NUMEQUAL OP_TOALTSTACK OP_2DROP OP_FROMALTSTACK"))
    return bytes(body)


def comparison_compiler(plan):
    source = Path(script.__file__).read_text(encoding="utf-8")
    if not plan.unit:
        source = change_once(source, "(self.mul(mix, xn), h1), (batch, f_c)",
                             "(self.mul(mix, xn), h1), (1, random_c), (batch, f_c)")
        source = change_once(source, "(*unit_base, *windowed)", "tuple(windowed)")
    if not plan.compact_copy:
        source = change_once(source, 'copy_point = asm("OP_2OVER OP_3 OP_PICK")', "copy_point = pick(3) * 3")
    words = compiler_namespace(script, source)
    if not plan.byte_rotations:
        blake = Path(blake2b_script.__file__).read_text(encoding="utf-8")
        blake = change_once(blake, '''        if count % 8 == 0:
            return ops.fragment("halo2-xor-ror64-bytes", a, b, parameters=(count // 8,))
''', "")
        words["Blake2b"] = compiler_namespace(blake2b_script, blake)["Blake2b"]

    kernel = words["msm_fragment"]
    if plan.batches > 1:
        # Keep the accumulator and table until the batch wrapper has consumed them.
        start = source.index('    end = asm("OP_FROMALTSTACK OP_DROP")')
        stop = source.index("\ndef witness(", start)
        partial = source[:start] + '''    return tables + start + bytes(addends) + bytes(step) * (windows - 1) + asm("OP_FROMALTSTACK OP_DROP")


''' + source[stop:]
        group = compiler_namespace(script, partial)["msm_fragment"]

        def fragment(forth, count, *, unit_term, paired_doubles=False):
            return batched_fragment(group, forth, count, plan)
    else:
        def fragment(forth, count, *, unit_term, paired_doubles=False):
            return kernel(forth, count, unit_term=plan.unit, width=plan.width, paired_doubles=paired_doubles)

    words["msm_fragment"] = fragment
    return words["Lock"]


def fixture_inputs():
    fixtures = tuple(read_fixture(path) for path in FIXTURES)
    profiles, publics, proofs = zip(*fixtures, strict=True)
    if not profiles[0] == profiles[1] == profiles[2] or tuple(map(scalar, publics)) != (9, 9, 16):
        raise AssertionError("comparison requires the pinned VK and public values 9, 9, 16")
    if len(set(proofs)) != 3:
        raise AssertionError("comparison requires the three distinct fixture proofs")
    unlocks = {path.stem: (public, push(script.witness(profile, public, proof)))
               for path, (profile, public, proof) in zip(FIXTURES, fixtures, strict=True)}
    return profiles[0], tuple(dict.fromkeys(publics)), unlocks


def measure(label, chain_gang):
    plan = PLANS[label]
    profile, publics, unlocks = fixture_inputs()
    compiler = comparison_compiler(plan)
    locks = {public: compiler(profile).compile(public) for public in publics}
    if label == PREFERRED and locks != {public: script.Lock(profile).compile(public) for public in publics}:
        raise AssertionError("preferred variant differs from the supported compiler")

    rows = []
    for public, lock in locks.items():
        for fixture, (source_public, unlock) in unlocks.items():
            expected = source_public == public
            actual, peaks = replay(lock, unlock)
            require_verdict("Script", f"{label} {scalar(public)} {fixture}", actual, expected)
            offline = {}
            for era, height in ERAS.items():
                if chain_gang:
                    verdict = chain_gang_accepts(lock, unlock, activation_height=height)
                    require_verdict(era, f"{label} {scalar(public)} {fixture}", verdict, expected)
                offline[era] = ("accepted" if expected else "rejected") if chain_gang else "not_run"
            parent, spend = synthetic_transactions(lock, unlock)
            rows.append({"public": scalar(public), "fixture": fixture, "lock_bytes": len(lock),
                         "lock_sha256": sha256(lock).hexdigest(), "unlock_bytes": len(unlock),
                         "unlock_sha256": sha256(unlock).hexdigest(), "creation_tx_bytes": len(parent.serialize()),
                         "spending_tx_bytes": len(spend.serialize()), "stack_items": peaks,
                         "local_script": "accepted" if actual else "rejected", "offline_chain_gang": offline})
    return label, {"plan": asdict(plan), "cases": rows}, locks


def timings(results, trials):
    _, _, unlocks = fixture_inputs()
    output = {}
    for fixture, (public, unlock) in unlocks.items():
        samples = {label: [] for label, _, _ in results}
        for trial in range(trials):
            order = list(results)
            Random(448 + trial).shuffle(order)
            for label, _, locks in order:
                start = perf_counter_ns()
                accepted = script_accepts(locks[public], unlock)
                elapsed_ms = (perf_counter_ns() - start) / 1_000_000
                require_verdict("serial timing", fixture, accepted, True)
                samples[label].append(elapsed_ms)
        output[fixture] = {label: round(median(values), 2) for label, values in samples.items()}
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plans", nargs="*", metavar="plan", help="recorded plan names, all if omitted")
    parser.add_argument("--chain-gang", action="store_true", help="also replay both offline rule sets")
    parser.add_argument("--jobs", type=int, default=2, choices=range(1, 5))
    parser.add_argument("--timing-trials", type=int, choices=(0, 5), default=0)
    args = parser.parse_args()
    names = args.plans or PLANS
    for label in names:
        if label not in PLANS:
            parser.error(f"unknown plan {label}. Choose from {', '.join(PLANS)}")

    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        results = list(pool.map(measure, names, [args.chain_gang] * len(names)))
    pins = json.loads((EVIDENCE / "unreleased-compression-passes.json").read_text(encoding="utf-8"))["public_9_replay_pins"]
    for label, report, _ in results:
        for row in report["cases"]:
            if row["public"] == 9 and row["lock_sha256"] != pins[label]:
                raise AssertionError(f"{label} no longer emits its recorded public 9 lock")
    print(json.dumps({
        "preferred": PREFERRED,
        "low_stack": LOW_STACK,
        "local_evaluator_median_ms": timings(results, args.timing_trials) if args.timing_trials else {},
        "node_admission": "outside_this_offline_comparison",
        "candidates": {label: report for label, report, _ in results},
    }, indent=2))


if __name__ == "__main__":
    main()
