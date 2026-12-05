"""Build and execute the Forth quantity predicates over authenticated-value fixtures."""

from hashlib import sha256
import json
from pathlib import Path

from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import decode_num, encode_num
from fourthgraph.compiler.lowering import compile_word
from fourthgraph.compiler.source import SourceCompiler


SOURCE = Path(__file__).resolve().parents[1] / "forth" / "policy.fth"


def main():
    source = SourceCompiler(SOURCE.read_text(), source_path=SOURCE)
    cases = {
        "issue-units": [(True, (10_000,)), (False, (10_001,)), (False, (9_999,))],
        "transfer-units": [(True, (10_000, 10_000)), (False, (6_000, 6_001))],
        "split-units": [(True, (10_000, 4_000, 6_000)), (False, (10_000, 4_000, 6_001)),
                        (False, (10_000, 10_000, 0))],
        "merge-units": [(True, (4_000, 6_000, 10_000)), (False, (4_000, 6_000, 9_999)),
                        (False, (6_000, 6_000, 10_000))],
    }
    artifacts = {}
    for entry, vectors in cases.items():
        script = compile_word(source.words[entry], "safe").script
        results = []
        for expected, units in vectors:
            try:
                stack, alt = evaluate(script, [encode_num(value) for value in units])
                passed = len(stack) == 1 and decode_num(stack[0]) != 0 and not alt
            except ScriptError:
                passed = False
            if passed != expected:
                raise ValueError(f"{entry} calculation for {units} returned {passed}")
            results.append({"units": units, "accepted": passed})
        artifacts[entry] = {"bytes": len(script), "sha256": sha256(script).hexdigest(), "vectors": results}
    print(json.dumps({"scope": "local Forth quantity predicates", "artifacts": artifacts}, indent=2))


if __name__ == "__main__":
    main()
