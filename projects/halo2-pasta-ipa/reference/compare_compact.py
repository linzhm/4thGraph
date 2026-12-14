"""Check the compact kernels against the default statement locks and time both builds."""

from collections import defaultdict
from hashlib import sha256
import json
import platform
from unittest.mock import patch

from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import script_operations

from blake2b_script import Blake2b
from compare_passes import fixture_inputs, timings
from halo2 import scalar
import script
from verify import synthetic_transactions

TRIALS = 10


def build(profile, public, compact):
    blake_fragments = {}
    msm_fragments = []
    emit_blake = Blake2b.fragment
    emit_msm = script.msm_fragment

    def capture_blake(self, counter, final):
        body = emit_blake(self, counter, final)
        blake_fragments[counter, final] = body
        return body

    def capture_msm(forth, count, **kwargs):
        body = emit_msm(forth, count, **kwargs)
        msm_fragments.append((3 * count + 2, body))
        return body

    with patch.object(Blake2b, "fragment", capture_blake), patch.object(script, "msm_fragment", capture_msm):
        lock = script.Lock(profile, compact=compact).compile(public)
    spans = []
    for key, body in blake_fragments.items():
        start = lock.find(body)
        while start != -1:
            spans.append((start, start + len(body), key, 2))
            start = lock.find(body, start + len(body))
    if len(spans) != 17:
        raise AssertionError("expected 17 BLAKE2b compression calls")
    (count, body), = msm_fragments
    start = lock.index(body)
    spans.append((start, start + len(body), "msm", count))
    spans.sort()
    remainder, cursor = [], 0
    for start, end, _, _ in spans:
        if start < cursor:
            raise AssertionError("overlapping kernels in compiled lock")
        remainder.append(lock[cursor:start])
        cursor = end
    remainder.append(lock[cursor:])
    return lock, spans, remainder


def trace(lock, spans, unlock):
    events = defaultdict(list)
    expected = 0
    for index, (start, end, label, count) in enumerate(spans):
        events[start].append((index, "input", count))
        expected += 1
        if label != "msm":
            events[end].append((index, "output", 1))
            expected += 1
    steps = {}
    cursor = 0
    for step, op in enumerate(script_operations(lock)):
        if cursor in events:
            steps[step] = events[cursor]
        cursor += len(op)
    step = 0
    snapshots = {}

    def observe(stack, _alt):
        nonlocal step
        for index, phase, count in steps.get(step, ()):
            snapshots[index, phase] = tuple(stack[-count:])
        step += 1

    stack, alt = evaluate(unlock)
    if alt or evaluate(lock, stack, observe_stack=observe) != ([b"\x01"], []):
        raise AssertionError("matching proof failed during kernel tracing")
    if len(snapshots) != expected:
        raise AssertionError("missing a complete kernel trace")
    return snapshots


def main():
    profile, publics, unlocks = fixture_inputs()
    locks = {}
    reports = {}
    for public in publics:
        default, compact = (build(profile, public, flag) for flag in (False, True))
        if default[2] != compact[2] or [span[2:] for span in default[1]] != [span[2:] for span in compact[1]]:
            raise AssertionError("the verifier changed outside the selected kernels")
        cases = {name: unlock for name, (source, unlock) in unlocks.items() if source == public}
        for name, unlock in cases.items():
            if trace(default[0], default[1], unlock) != trace(compact[0], compact[1], unlock):
                raise AssertionError(f"{name}: compression transcript or MSM operands changed")
        for label, (lock, spans, other) in (("default", default), ("compact", compact)):
            locks.setdefault(label, {})[public] = lock
            parent, spend = synthetic_transactions(lock, next(iter(cases.values())))
            blake_bytes = sum(end - start for start, end, key, _ in spans if key != "msm")
            msm_bytes = sum(end - start for start, end, key, _ in spans if key == "msm")
            reports.setdefault(str(scalar(public)), {})[label] = {
                "lock_bytes": len(lock),
                "lock_sha256": sha256(lock).hexdigest(),
                "blake2b_compression_bytes": blake_bytes,
                "ipa_msm_bytes": msm_bytes,
                "other_lock_bytes": sum(map(len, other)),
                "creation_tx_bytes": len(parent.serialize()),
                "spending_tx_bytes": len(spend.serialize()),
            }

    medians = timings([(label, {}, values) for label, values in locks.items()], TRIALS)
    print(json.dumps({
        "scope": "complete local Script with original public proof fixtures",
        "lock_results": reports,
        "equal_blake2b_compressions_per_proof": 17,
        "ipa_msm_operands": "byte_identical",
        "outside_selected_kernels": "byte_identical",
        "local_evaluator_serial_interleaved_median_ms": medians,
        "timing_trials_per_build_and_proof": TRIALS,
        "timing_environment": {"python": platform.python_version(), "os": platform.system(),
                               "architecture": platform.machine()},
    }, indent=2))


if __name__ == "__main__":
    main()
