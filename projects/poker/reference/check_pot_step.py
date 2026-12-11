"""Verify the Forth WASM one-pot transition against funded Hold'em vectors."""

import argparse
import json
from pathlib import Path
import struct

from check_dynamic_raise import compile_action_wasm
from check_forth_side_pot import FIXTURE, SCORES, showdown_vector
from check_preflop_actions import BettingWasm
from replay_e02_forth import PROJECT
from setup_race import check

POT = 1
RETURN = 2
DONE = 0


def step(wasm, floor, records, button):
    request = struct.pack("<QBB", floor, len(records), button)
    request += b"".join(struct.pack("<QQ", amount, rank) for amount, rank in records)
    memory = wasm.exports["memory"]
    memory.write(wasm.store, request, 4096)
    length = wasm.exports["settle-pot-step"](wasm.store, 4096, 8192)
    if length == 0:
        return None
    return struct.unpack("<" + "Q" * (len(records) + 4), memory.read(wasm.store, 8192, 8192 + length))


def replay(wasm, records, button, expected):
    floor, pending = 0, sum(amount for amount, _ in records)
    for wanted in expected:
        actual = step(wasm, floor, records, button)
        check(actual == wanted, ("pot continuation disagrees with reference", actual, wanted))
        new_floor, paid, remaining, _, *awards = actual
        check(new_floor > floor and sum(awards) == paid and paid + remaining == pending, actual)
        floor, pending = new_floor, remaining
    check(step(wasm, floor, records, button) == (floor, 0, 0, DONE, *(0 for _ in records)), "terminal state")
    return expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    args = parser.parse_args()
    args.workspace.mkdir(parents=True, exist_ok=True)
    wasm = BettingWasm(compile_action_wasm(args.cli, PROJECT / "forth" / "pot-step.fth", args.workspace))
    fixture = json.loads(FIXTURE.read_bytes())
    _, _, matched = showdown_vector(fixture)
    wheel, trips, pair = SCORES
    for label, records, button, expected in (
        ("side-pot", tuple(zip(matched, SCORES, strict=True)), 0,
         [(101, 303, 400, POT, 303, 0, 0), (301, 400, 0, POT, 0, 400, 0)]),
        ("tie-and-odd-chip", tuple(zip(matched, (trips, wheel, wheel), strict=True)), 0,
         [(101, 303, 400, POT, 0, 152, 151), (301, 400, 0, POT, 0, 200, 200)]),
        ("odd-chip-with-button-moved", tuple(zip(matched, (trips, wheel, wheel), strict=True)), 1,
         [(101, 303, 400, POT, 0, 151, 152), (301, 400, 0, POT, 0, 200, 200)]),
        ("two-side-pots-and-folded-chips", ((100, wheel), (200, trips), (300, pair), (300, 1), (200, 0)), 0,
         [(100, 500, 600, POT, 500, 0, 0, 0, 0), (200, 400, 200, POT, 0, 400, 0, 0, 0),
          (300, 200, 0, POT, 0, 0, 200, 0, 0)]),
        ("uncalled-excess", ((100, wheel), (200, trips), (250, pair)), 0,
         [(100, 300, 250, POT, 300, 0, 0), (200, 200, 50, POT, 0, 200, 0),
          (250, 50, 0, RETURN, 0, 0, 50)]),
    ):
        print(label, replay(wasm, records, button, expected))
    check(step(wasm, 1, ((100, wheel), (200, trips)), 0) is None, "nonexistent cap accepted")
    check(step(wasm, 100, ((100, wheel), (200, 0)), 0) is None, "retired seat received an uncalled bet")


if __name__ == "__main__":
    main()
