#!/usr/bin/env python3
"""Recompute transaction IDs, funded links, proof vectors and amounts offline."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

from dleq_spend import G, P, Q


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(reader, size):
    data = reader.read(size)
    require(len(data) == size, "truncated bytes")
    return data


def number(reader, size):
    return int.from_bytes(read(reader, size), "little")


def compact(reader):
    marker = number(reader, 1)
    return marker if marker < 253 else number(reader, {253: 2, 254: 4, 255: 8}[marker])


def parse(entry):
    data = bytes.fromhex(entry["raw"])
    txid = sha256(sha256(data).digest()).digest()[::-1].hex()
    require(entry["txid"] == txid and entry.get("bytes", len(data)) == len(data), txid)
    raw = BytesIO(data)
    version = number(raw, 4)
    inputs = []
    for _ in range(compact(raw)):
        parent, index = read(raw, 32)[::-1].hex(), number(raw, 4)
        unlocking, sequence = read(raw, compact(raw)), number(raw, 4)
        inputs.append((parent, index, unlocking, sequence))
    outputs = [(number(raw, 8), read(raw, compact(raw)).hex()) for _ in range(compact(raw))]
    locktime = number(raw, 4)
    require(not raw.read(1), "unexpected transaction suffix")
    if "outputs" in entry:
        claimed = entry["outputs"]
        if claimed and isinstance(claimed[0], dict):
            claimed = [[output["amount_satoshis"], output["script"]] for output in claimed]
        require([list(output) for output in outputs] == claimed, "output evidence differs from raw transaction")
    return version, inputs, outputs, locktime


def pushes(script):
    reader = BytesIO(script)
    items = []
    while reader.tell() < len(script):
        prefix = number(reader, 1)
        size = prefix if prefix < 76 else number(reader, {76: 1, 77: 2, 78: 4}[prefix])
        items.append(read(reader, size))
    return items


def verify_bundle(report):
    cases, bundle = report["cases"], report["dleq"]
    _, fold_inputs, fold_outputs, _ = parse(cases["fold"])
    _, default_inputs, default_outputs, _ = parse(cases["default"])
    fold_parent, fold_index, script, _ = fold_inputs[0]
    require(fold_parent == cases["fund"]["txid"] and fold_index == 0, "fold-to-fund outpoint mismatch")
    require(default_inputs[0][:2] == (cases["fold"]["txid"], 1), "default-to-fold outpoint mismatch")
    require([amount for amount, _ in fold_outputs] == [48000, 102000], "wrong actual fold outputs")
    require([amount for amount, _ in default_outputs] == [40000, 62000], "wrong actual default outputs")

    deck = [[bytes.fromhex(value) for value in pair] for pair in bundle["encrypted_deck_le"]]
    require(len(deck) == 52 and len({tuple(pair) for pair in deck}) == 52, "malformed encrypted deck fixture")
    deck_hash = sha256(b"".join(value for pair in deck for value in pair)).digest()
    require(bundle["final_deck_sha256"] == deck_hash.hex(), "wrong deck digest")
    fold_event = bytes.fromhex(report["fixture_events_hex"][0])
    label = sha256(sha256(fold_event).digest() + deck_hash).digest()
    parts = pushes(script)
    require(len(parts) == 27 and parts[-1] == fold_event, "missing or extra witness inputs")
    source_utxo = bytes.fromhex(parse(cases["fund"])[2][0][1])
    require(sha256(source_utxo).hexdigest() == report["locks"]["fold"]["sha256"], "wrong source script")
    require([entry["slot"] for entry in bundle["vectors"]] == [7, 8, 9, 11, 13], "unexpected share slot set")
    for index, entry in enumerate(reversed(bundle["vectors"])):
        slot = entry["slot"]
        blobs = {name: bytes.fromhex(value) for name, value in entry["public_values_le"].items()}
        values = {name: int.from_bytes(value, "little") for name, value in blobs.items()}
        d, a, b, z = (values[key] for key in ("d", "a", "b", "z"))
        require(deck[slot] == [blobs["r"], blobs["s"]], "share context has the wrong ciphertext")
        context = sha256(b"poker-dleq-share-witness-v1\x00" + label + bytes([slot]) +
                         G.to_bytes(256, "little") + b"".join(blobs[name] for name in ("r", "s", "y"))).digest()
        require(entry["context_sha256"] == context.hex(), "invalid challenge context")
        challenge = int.from_bytes(sha256(context + blobs["d"] + blobs["a"] + blobs["b"]).digest(), "little")
        witness = [blobs[name] for name in ("d", "root", "a", "b", "z")]
        require(parts[1 + index * 5:6 + index * 5] == witness, "the spend omitted or changed a share")
        require(blobs["d"] not in source_utxo, "funding lock exposed a release share")
        require(0 < values["root"] <= Q and pow(values["root"], 2, P) == d, "invalid share subgroup witness")
        require(pow(G, z, P) == a * pow(values["y"], challenge, P) % P, "first DLEQ equation failed")
        require(pow(values["r"], z, P) == b * pow(d, challenge, P) % P, "second DLEQ equation failed")
    if report["late_parent"]:
        require(cases["fold"]["block"] == cases["default"]["block"], "late-parent counterexample not reproduced")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", nargs="?", type=Path, default=Path("evidence"))
    directory = parser.parse_args().evidence
    project = Path(__file__).resolve().parent.parent
    paths = sorted(directory.glob("*regtest*.json"))
    require(bool(paths), "no regtest evidence found")
    for path in paths:
        report = json.loads(path.read_bytes())
        if runner := report.get("runner_sha256"):
            require(sha256((project / "experiments/setup_race.py").read_bytes()).hexdigest() == runner, path.name)
        for file, digest in report.get("source_sha256", {}).items():
            require(sha256((project / "experiments" / file).read_bytes()).hexdigest() == digest, file)
        for entry in report["cases"].values():
            parse(entry)
        if report["profile"] == "poker-e02-pushtx-dleq-fixed-outputs-v1":
            verify_bundle(report)
        if report["profile"] == "poker-fixed-outputs-sponsored-fee-v1":
            _, inputs, outputs, _ = parse(report["cases"]["sponsored"])
            parent = report["cases"]["fund"]
            _, _, parent_outputs, _ = parse(parent)
            require([item[:2] for item in inputs] == [(parent["txid"], 0), (parent["txid"], 1)],
                    "sponsored transaction uses the wrong inputs")
            require(sum(value for value, _ in outputs) == 102000 and parent_outputs[1][0] == 4000,
                    "fee input or protected payouts differ from the fixture")
        print(f"{path.name}: verified {len(report['cases'])} raw transactions")


if __name__ == "__main__":
    main()
