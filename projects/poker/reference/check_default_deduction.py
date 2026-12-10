"""Check the compiled Poker deduction word with the local Script evaluator."""

import json
from pathlib import Path
import subprocess
import sys

from fourthgraph.bsv.evaluate import ScriptError, evaluate
from fourthgraph.bsv.script import encode_num


def main():
    source = Path(__file__).resolve().parents[1] / "forth" / "default-deduction.fth"
    artifact = json.loads(subprocess.check_output([
        sys.executable, "-m", "fourthgraph.workflow.protocol", str(source),
        "--entry", "default-deduction",
    ]))
    script = bytes.fromhex(artifact["script_hex"])

    # E01, E02, and the zero-debit case for two active players.
    for inputs, expected in [
        ((6, 60_000, 0), 240_000),
        ((2, 22_000, 6_000), 6_000),
        ((2, 22_000, 0), 0),
    ]:
        actual = evaluate(script, list(map(encode_num, inputs)))
        if actual != ([encode_num(expected)], []):
            raise ValueError(f"{inputs}: expected deduction of {expected}, got {actual}")

    # Reject an invalid player count, a balance above W, and an oversized result.
    for inputs in [(1, 22_000, 6_000), (10, 22_000, 6_000), (2, 22_000, 22_001),
                   (9, 2_100_000_000_000_000, 0)]:
        try:
            evaluate(script, list(map(encode_num, inputs)))
        except ScriptError:
            continue
        raise ValueError(f"{inputs}: invalid input was accepted")

    print(f"Poker default deduction: {len(script)} Script bytes, 3 accepted and 4 rejected vectors")


if __name__ == "__main__":
    main()
