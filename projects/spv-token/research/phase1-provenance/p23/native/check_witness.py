"""Stream Circom BLS12-381 R1CS rows and verify a complete binary witness."""
import argparse
import json
from pathlib import Path
import struct
from time import perf_counter

FR = int("73eda753299d7d483339d80809a1d80553bda402fffe5bfeffffffff00000001", 16)
TERM = struct.Struct("<I32s")
U32 = struct.Struct("<I")
HEADER = struct.Struct("<IQ")


def exact(f, size):
    data = f.read(size)
    if len(data) != size:
        raise ValueError("truncated section")
    return data


def sections(f, magic, version):
    f.seek(0, 2)
    end = f.tell()
    f.seek(0)
    if exact(f, 4) != magic or U32.unpack(exact(f, 4))[0] != version:
        raise ValueError("unexpected binary format")
    found = {}
    for _ in range(U32.unpack(exact(f, 4))[0]):
        kind, size = HEADER.unpack(exact(f, 12))
        if kind in found or size > end - f.tell():
            raise ValueError("invalid section map")
        found[kind] = f.tell(), size
        f.seek(size, 1)
    if f.tell() != end:
        raise ValueError("trailing bytes")
    return found


def field(f):
    if U32.unpack(exact(f, 4))[0] != 32 or int.from_bytes(exact(f, 32), "little") != FR:
        raise ValueError("expected canonical BLS12-381 scalar field")


def load_witness(path, nwires):
    values = []
    with path.open("rb") as f:
        s = sections(f, b"wtns", 2)
        f.seek(s[1][0])
        field(f)
        if U32.unpack(exact(f, 4))[0] != nwires or s[2][1] != nwires * 32:
            raise ValueError("witness length differs from circuit")
        f.seek(s[2][0])
        for start in range(0, nwires, 65536):
            chunk = exact(f, 32 * min(65536, nwires-start))
            words = [int.from_bytes(w, "little") for (w,) in struct.iter_unpack("32s", chunk)]
            if max(words) >= FR:
                raise ValueError("noncanonical witness value")
            values.extend(words)
    if values[0] != 1:
        raise ValueError("witness constant must equal one")
    return values


def check(r1cs, wtns):
    start = perf_counter()
    with r1cs.open("rb", buffering=4 << 20) as f:
        s = sections(f, b"r1cs", 1)
        f.seek(s[1][0])
        field(f)
        nwires, outputs, public, private, labels, rows = struct.unpack("<IIIIQI", exact(f, 28))
        if 4 in s and s[4][1] > 4:
            raise ValueError("custom gates require a different checker")
        vals = load_witness(wtns, nwires)
        f.seek(s[2][0])
        end = s[2][0] + s[2][1]
        # Small constants dominate the serialized linear combinations.
        common = {k.to_bytes(32, "little"): k for k in range(257)}
        common[(FR-1).to_bytes(32,"little")] = -1
        for row in range(rows):
            sides = []
            for _ in range(3):
                count = U32.unpack(exact(f, 4))[0]
                if count * TERM.size > end - f.tell():
                    raise ValueError("constraint exceeds section")
                value = 0
                for wire, encoded in TERM.iter_unpack(exact(f, count * TERM.size)):
                    coeff = common.get(encoded)
                    if coeff is None:
                        coeff = int.from_bytes(encoded, "little")
                        if coeff >= FR:
                            raise ValueError("noncanonical coefficient")
                    value += coeff * vals[wire]
                sides.append(value)
            if (sides[0] * sides[1] - sides[2]) % FR:
                raise ValueError(f"unsatisfied R1CS row {row}")
        if f.tell() != end:
            raise ValueError("trailing constraints")
    return dict(accepted=True, field="BLS12-381 Fr", checked_rows=rows, wires=nwires,
                public_inputs=public, outputs=outputs, witness_bytes=wtns.stat().st_size,
                wall_s=round(perf_counter() - start, 6))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("r1cs", type=Path)
    p.add_argument("wtns", type=Path)
    args = p.parse_args()
    print(json.dumps(check(args.r1cs, args.wtns)))
