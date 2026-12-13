"""Compile and evaluate Coloroot's Forth policy predicates."""

from functools import cache
from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import decode_num, encode_num
from fourthgraph.compiler.lowering import compile_word
from fourthgraph.compiler.source import SourceCompiler


SOURCE = Path(__file__).resolve().parents[2] / "forth" / "policy.fth"


@cache
def _source():
    return SourceCompiler(SOURCE.read_text(), source_path=SOURCE)


@cache
def _predicate(entry):
    word = _source().words[entry]
    if word.lock is None:
        raise KeyError(entry)
    return len(word.takes), compile_word(word, "safe").script


def quantity_script(entry: str) -> bytes:
    """Return the compiled Script for a named Forth quantity predicate."""
    return _predicate(entry)[1]


def validate_units(entry: str, units: tuple[int, ...]) -> bool:
    """Check quantities after the caller authenticates their transaction slots."""
    arity, script = _predicate(entry)
    if len(units) != arity or any(type(value) is not int or value.bit_length() > 64 for value in units):
        return False
    return _accepted(script, [encode_num(value) for value in units])


def validate_issue_inputs(actual: bytes, anchor: bytes, sponsor: bytes) -> bool:
    """Compare the wire input vector with the approved anchor and selected sponsor."""
    values = [actual, anchor, sponsor]
    if any(type(value) is not bytes for value in values):
        return False
    return _accepted(_predicate("issue-input-order")[1], values)


def _accepted(script: bytes, values: list[bytes]) -> bool:
    try:
        stack, alt = evaluate(script, values)
    except ScriptError:
        return False
    return len(stack) == 1 and decode_num(stack[0]) != 0 and not alt


def main():
    cases = {
        "issue-units": [(True, (10_000,)), (False, (10_001,)), (False, (9_999,)), (False, (10_000.0,))],
        "transfer-units": [(True, (10_000, 10_000)), (False, (6_000, 6_001)),
                           (False, (0, 0)), (False, (True, 1)), (False, (-1, -1)),
                           (False, (2**64 - 1, 2**64 - 1)), (False, (2**64, 2**64)),
                           (False, (10_000,)), (False, (10_000, 10_000, 1))],
        "split-units": [(True, (10_000, 4_000, 6_000)), (False, (10_000, 4_000, 6_001)),
                        (False, (10_000, 10_000, 0))],
        "merge-units": [(True, (4_000, 6_000, 10_000)), (False, (4_000, 6_000, 9_999)),
                        (False, (6_000, 6_000, 10_000))],
    }
    artifacts = {}
    for entry, vectors in cases.items():
        script = quantity_script(entry)
        results = []
        for expected, units in vectors:
            passed = validate_units(entry, units)
            if passed != expected:
                raise ValueError(f"{entry} calculation for {units} returned {passed}")
            results.append({"units": units, "accepted": passed})
        artifacts[entry] = {"bytes": len(script), "sha256": sha256(script).hexdigest(),
                            "script_hex": script.hex(), "vectors": results}
    print(json.dumps({"scope": "local Forth quantity predicates", "artifacts": artifacts}, indent=2))


if __name__ == "__main__":
    main()
