"""Offline point-multiplication experiment; not a poker transaction witness builder."""

import argparse
import json
from pathlib import Path
import subprocess
from time import perf_counter

from fourthgraph.bsv.script import push, script_operations
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA
from fourthgraph.bsv.transaction import Input, Output, Transaction, hash256, preimage_all

from check_signed_private_spends import compile_forth, source


FIELD = (1 << 256) - (1 << 32) - 977
ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
G = (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
     0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8)


def add(left, right):
    if left is None:
        return right
    if right is None:
        return left
    x1, y1 = left
    x2, y2 = right
    if x1 == x2 and (y1 + y2) % FIELD == 0:
        return None
    slope = ((3 * x1 * x1 * pow(2 * y1, -1, FIELD)) if x1 == x2
             else ((y2 - y1) * pow(x2 - x1, -1, FIELD))) % FIELD
    x = (slope * slope - x1 - x2) % FIELD
    return x, (slope * (x1 - x) - y1) % FIELD


def multiply(scalar, point=G):
    result = None
    scalar %= ORDER
    while scalar:
        if scalar & 1:
            result = add(result, point)
        point = add(point, point)
        scalar >>= 1
    return result


def scalar_bytes(value):
    return value.to_bytes(32, "little")


def point_bytes(point):
    return bytes(64) if point is None else scalar_bytes(point[0]) + scalar_bytes(point[1])


def packet(base, result, k, a, digest, *, first_shift=1):
    header = point_bytes(base) + point_bytes(result) + scalar_bytes(k) + scalar_bytes(a)
    if not k:
        return header + bytes(704)
    pieces = []
    for d in range(first_shift, first_shift + 99):
        if not (digest + G[0] * d) % ORDER or not (digest - G[0] * d) % ORDER:
            continue
        u = multiply(d)
        w = add(result, u)
        if w is None:
            continue
        r = w[0]
        if not FIELD - ORDER <= r < ORDER:
            continue
        b = ((r * (a + d) * pow(k, -1, ORDER) - digest) * pow(r, -1, ORDER)) % ORDER
        v = multiply(b)
        j = add(base, v)
        s = r * pow(k, -1, ORDER) % ORDER
        if j is None or not s or not (digest + G[0] * b) % ORDER or not (digest - G[0] * b) % ORDER:
            continue
        pieces.append(scalar_bytes(d) + point_bytes(u) + point_bytes(w) + scalar_bytes(b)
                      + point_bytes(v) + point_bytes(j) + scalar_bytes(s))
        if len(pieces) == 2:
            break
    assert len(pieces) == 2
    return header + b"".join(pieces)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deferred", action="store_true")
    args = parser.parse_args()
    cli = "4thg"
    root = Path(__file__).resolve().parents[1]
    sizes = {"reveal-context": 32, "reveal-key": 33, "reveal-key-x": 32, "reveal-key-y": 32,
             "reveal-c1": 33, "reveal-c1-x": 32, "reveal-c1-y": 32,
             "reveal-c2-x": 32, "reveal-c2-y": 32, "reveal-board-contexts": 192,
             "reveal-board-keys": 198, "reveal-board-keys-xy": 384, "reveal-card-points": 3328}
    filename = "reveal-checksig-deferred.fth" if args.deferred else "reveal-checksig.fth"
    entry = "reveal-native-multiply-deferred-lock" if args.deferred else "reveal-native-multiply-lock"
    lock = compile_forth(cli, root / "forth" / filename, entry,
                         {name: bytes(size) for name, size in sizes.items()})
    operations = list(script_operations(lock))
    suffix = b"".join(operations[operations.index(b"\xab") + 1:])
    parent = source("CHECKSIG multiplication fixture", 1000, lock)
    spend = Transaction((Input(parent.txid_wire(), 0),), (Output(999, b"\x51"),))
    preimage = preimage_all(spend, 0, 1000, suffix)
    digest = int.from_bytes(hash256(preimage), "big") % ORDER
    base, k, a = multiply(11), 13, 17
    actual = add(multiply(k, base), multiply(a))
    infinite_a = (-11 * k) % ORDER
    cases = [("valid", packet(base, actual, k, a, digest), True),
             ("negated-result-fresh-witness", packet(base, (actual[0], (-actual[1]) % FIELD), k, a, digest), False),
             ("changed-result-fresh-witness", packet(base, add(actual, G), k, a, digest), False),
             ("infinite-result", packet(base, None, k, infinite_a, digest), True),
             ("zero-scalar", packet(base, multiply(a), 0, a, digest), True),
             ("zero-scalar-zero-generator", packet(base, None, 0, 0, digest), True),
             ("zero-scalar-wrong-result", packet(base, multiply(a + 1), 0, a, digest), False)]
    if args.deferred:
        ordinary = cases[0][1]
        alternate = digest * pow(G[0], -1, ORDER) % ORDER
        assert (digest - alternate * G[0]) % ORDER == 0
        high_result = add(multiply(ORDER - 1, base), multiply(ORDER - 1))
        zero_shift = packet(base, actual, k, a, digest, first_shift=0)
        assert zero_shift[192:224] == bytes(32)
        cases += [
            ("highest-canonical-scalars", packet(base, high_result, ORDER - 1, ORDER - 1, digest), True),
            ("zero-shift", zero_shift, True),
            ("infinite-base", packet(None, multiply(a), k, a, digest), True),
            ("infinite-base-and-zero-scalar", packet(None, multiply(a), 0, a, digest), True),
            ("invalid-base-and-zero-scalar", scalar_bytes(FIELD) + cases[4][1][32:], False),
            ("zero-positive-generator-signature", packet(base, multiply(-alternate), 0, ORDER - alternate, digest), True),
            ("zero-negative-generator-signature", packet(base, multiply(alternate), 0, alternate, digest), True),
            ("duplicate-shift", ordinary[:544] + ordinary[192:544], False),
        ]
        for name, offset, value in (
            ("point-x-at-field-modulus", 64, FIELD),
            ("point-y-at-field-modulus", 96, FIELD),
            ("multiplier-at-group-order", 128, ORDER),
            ("generator-coefficient-at-group-order", 160, ORDER),
            ("shift-at-group-order", 192, ORDER),
            ("signature-s-at-group-order", 512, ORDER),
            ("signature-s-zero-for-nonzero-multiplier", 512, 0),
        ):
            cases.append((name, ordinary[:offset] + scalar_bytes(value) + ordinary[offset + 32:], False))
    print("case,lock_bytes,unlock_bytes,accepted,elapsed_ms")
    for name, proof, expected in cases:
        unlocking = push(preimage) + push(proof)
        signed = spend.with_script(0, unlocking)
        request = {"schema": REQUEST_SCHEMA, "transaction_hex": signed.serialize().hex(),
                   "parents": [parent.serialize().hex()], "utxo_heights": [1000],
                   "spend_height": 1001, "activation_height": 2}
        start = perf_counter()
        run = subprocess.run([cli, "validate-spend", "-"], input=json.dumps(request),
                             text=True, capture_output=True)
        elapsed = 1000 * (perf_counter() - start)
        assert run.returncode in (0, 3), (name, run.returncode, run.stdout, run.stderr)
        accepted = json.loads(run.stdout)["status"] == "accepted"
        print(f"{name},{len(lock)},{len(unlocking)},{str(accepted).lower()},{elapsed:.2f}")
        assert accepted == expected, (name, run.stdout)


if __name__ == "__main__":
    main()
