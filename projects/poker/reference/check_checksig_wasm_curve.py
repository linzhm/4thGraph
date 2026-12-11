"""Compare the Forth/WASM curve arithmetic with independent affine arithmetic."""

import argparse
from pathlib import Path
from random import Random
import shutil
from tempfile import TemporaryDirectory

from wasmtime import Instance, Module, Store

from check_checksig_multiply import FIELD, G, ORDER, add, multiply, point_bytes, scalar_bytes
from check_dynamic_raise import compile_action_wasm

CURVE = Path(__file__).resolve().parents[1] / "forth/reveal-wasm-curve.fth"
EXPORTS = (
    "rw-scalar-add", "rw-scalar-sub", "rw-scalar-mul", "rw-scalar-inv",
    "rw-scalar-canonical?", "rw-scalar-reduce", "rw-point-canonical?", "rw-point-add",
    "rw-point-mul", "rw-point-negate", "rw-generator-mul", "rw-digest-scalar",
    "rw-decode-arkworks",
)


def check_curve(wasm):
    store = Store()
    exports = Instance(store, Module(store.engine, wasm), []).exports(store)
    memory = exports["memory"]
    left, right, out = 8193, 8301, 8411  # Exercise the byte-addressed ABI at unaligned addresses.
    random = Random(405)
    calls = 0

    def call(word, *args):
        nonlocal calls
        calls += 1
        return exports[word](store, *args)

    def put(value, address):
        memory.write(store, value, address)

    def check(expected, address):
        actual = bytes(memory.read(store, address, address + len(expected)))
        assert actual == expected, (calls, actual.hex(), expected.hex())

    values = [0, 1, 2, 2**32 - 1, 2**64 - 1, 2**128 - 1, ORDER - 2, ORDER - 1]
    values.extend(random.randrange(ORDER) for _ in range(40))
    for a, b in zip(values, reversed(values), strict=True):
        put(scalar_bytes(a), left)
        assert call("rw-scalar-canonical?", left)
        for word, value in (("rw-scalar-add", a + b), ("rw-scalar-sub", a - b), ("rw-scalar-mul", a * b)):
            for destination in (out, left, right):
                put(scalar_bytes(a), left)
                put(scalar_bytes(b), right)
                call(word, left, right, destination)
                check(scalar_bytes(value % ORDER), destination)
        if a:
            put(scalar_bytes(a), left)
            call("rw-scalar-inv", left, left)
            check(scalar_bytes(pow(a, -1, ORDER)), left)

    for a in (0, 1, ORDER - 1, ORDER, ORDER + 1, 2**256 - 1):
        put(scalar_bytes(a), left)
        assert bool(call("rw-scalar-canonical?", left)) == (a < ORDER)
        call("rw-scalar-reduce", left, left)
        check(scalar_bytes(a % ORDER), left)
        put(a.to_bytes(32, "big"), left)
        call("rw-digest-scalar", left, out)
        check(scalar_bytes(a % ORDER), out)

    scalars = (0, 1, 2, 3, 15, ORDER - 2, ORDER - 1, 2**255, *(random.randrange(ORDER) for _ in range(22)))
    for scalar in scalars:
        put(scalar_bytes(scalar), left)
        call("rw-generator-mul", left, out)
        point = multiply(scalar)
        check(point_bytes(point), out)
        assert call("rw-point-canonical?", out)
        if point is not None:
            x, y = point
            for flag in (0, 128):
                put(scalar_bytes(x) + bytes([flag]), left)
                assert call("rw-decode-arkworks", left, out)
                decoded = (x, y if (y > FIELD // 2) == bool(flag) else FIELD - y)
                check(point_bytes(decoded), out)

    for invalid in (scalar_bytes(0) + b"\x40", scalar_bytes(FIELD) + b"\x00", bytes(33)):
        put(invalid, left)
        assert not call("rw-decode-arkworks", left, out)

    opposite = G[0], (-G[1]) % FIELD
    point_pairs = [(None, None), (None, G), (G, None), (G, G), (G, opposite)]
    point_pairs.extend((multiply(random.randrange(ORDER)), multiply(random.randrange(ORDER))) for _ in range(15))
    for a, b in point_pairs:
        put(point_bytes(a), left)
        put(point_bytes(b), right)
        call("rw-point-add", left, right, left)
        check(point_bytes(add(a, b)), left)
        call("rw-point-negate", right, right)
        check(point_bytes(None if b is None else (b[0], (-b[1]) % FIELD)), right)

    for invalid in ((0, 1), (FIELD, 1), (1, FIELD), (G[0], G[1] - 1)):
        put(point_bytes(invalid), left)
        assert not call("rw-point-canonical?", left)

    point_products = [(0, G), (1, None), (2, None), (ORDER - 1, opposite)]
    point_products.extend((random.randrange(ORDER), multiply(random.randrange(ORDER))) for _ in range(15))
    for scalar, point in point_products:
        put(scalar_bytes(scalar), left)
        put(point_bytes(point), right)
        call("rw-point-mul", left, right, right)
        check(point_bytes(multiply(scalar, point)), right)

    return calls


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        workspace = Path(directory)
        shutil.copy(CURVE, workspace / CURVE.name)
        source = workspace / "curve-entries.fth"
        source.write_text(f"REQUIRE {CURVE.name}\n" + "".join(f"export {word}\n" for word in EXPORTS))
        wasm = compile_action_wasm(args.cli, source, workspace)
        calls = check_curve(wasm)
    print(f"{calls} Forth WASM curve calls matched the independent arithmetic ({len(wasm)} artifact bytes)")


if __name__ == "__main__":
    main()
