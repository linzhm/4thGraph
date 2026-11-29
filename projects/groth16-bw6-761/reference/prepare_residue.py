"""Evaluate the compiled public witness helper for the runtime residue profile."""

import argparse
import json
from pathlib import Path

from build import RESIDUE_PROFILE, decode_hex
from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import decode_num


def read_helper(bundle):
    descriptor = json.loads((bundle / "descriptor.json").read_bytes())
    if descriptor["profile"] != RESIDUE_PROFILE:
        raise ValueError("expected the BW6-761 runtime residue bundle")
    return (bundle / "prepare-residue.script").read_bytes(), int(descriptor["base_field_modulus"], 16)


def prepare(helper, public_input, proof):
    script, prime = helper
    if len(public_input) != 48 or len(proof) != 576:
        raise ValueError("expected one 48-byte public input and a 576-byte proof")
    stack, alt = evaluate(script, [public_input + proof])
    coords = [decode_num(coord) for coord in stack]
    if len(coords) != 6 or alt or not any(coords) or any(not 0 <= coord < prime for coord in coords):
        raise RuntimeError("unexpected residue witness output")
    return b"".join(coord.to_bytes(96, "little") for coord in coords)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("public_input", help="the 48-byte scalar in lowercase little-endian hexadecimal")
    parser.add_argument("proof", help="the 576-byte proof in lowercase little-endian hexadecimal")
    args = parser.parse_args()
    print(prepare(read_helper(args.bundle), decode_hex(args.public_input, 48), decode_hex(args.proof, 576)).hex())
