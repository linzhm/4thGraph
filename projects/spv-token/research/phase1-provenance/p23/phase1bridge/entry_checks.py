"""Check the exported P08 fixture through the built Phase 2 binary."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile


P08_SHA = "02b168f8025b2cc687d1d21274706f283fef7594c721e44ba2f17ef5aac397aa"
SMOKE_CS_SHA = "041876640df4898c4765ed70dc3bd354d6a805d9bffeab672a96777020c95c92"
SMOKE_WITNESS_SHA = "a805dc047f9968054643d395eefeec2f8fde0e64ac47d6bcab18e6fe197b2f10"


def run(binary, options, expect_error=None):
    args = [str(binary)]
    for key, value in options.items():
        args.extend([f"-{key}", str(value)])
    result = subprocess.run(args, capture_output=True, text=True)
    if expect_error:
        if result.returncode == 0 or expect_error not in result.stderr.splitlines()[-1]:
            raise RuntimeError(f"unexpected diagnostic: {result.stderr}")
        return result.stderr.splitlines()[-1]
    if result.returncode:
        raise RuntimeError(result.stderr)
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prover", required=True, type=Path)
    parser.add_argument("--ptau", required=True, type=Path)
    parser.add_argument("--sample", required=True, type=Path,
                        help="directory exported by go run ./cmd/smoke -export DIR")
    opts = parser.parse_args()
    if opts.ptau.stat().st_size != 529457:
        raise ValueError("expected P08 fixture")
    buf = bytearray(opts.ptau.read_bytes())
    if hashlib.sha256(buf).hexdigest() != P08_SHA:
        raise ValueError("P08 fixture SHA-256 mismatch")
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        base = {"stage": "sample", "r1cs": opts.sample / "sample.r1cs", "r1cs-sha256": SMOKE_CS_SHA,
                "witness": opts.sample / "sample.wtns", "witness-sha256": SMOKE_WITNESS_SHA,
                "expected-public": "70", "ptau-sha256": P08_SHA}
        initial = run(opts.prover, base | {"ptau": opts.ptau, "keys": d / "keys", "out": d / "one"})
        pk, vk = initial["saved_keys"]["PK"], initial["saved_keys"]["VK"]
        saved = base | {"keys": d / "keys", "reuse-pk-sha256": pk, "reuse-vk-sha256": vk}
        repeat = run(opts.prover, saved | {"out": d / "two"})
        if not (initial["verified"] and repeat["verified"] and repeat["vk_sha256"] == vk):
            raise RuntimeError("receipt or key resume failed")
        rejects = {}
        bad = "00" * 32
        for field, value, error in [
            ("expected-public", "71", "target public scalar differs"),
            ("r1cs-sha256", bad, "wrong digest"),
            ("witness-sha256", bad, "wrong digest"),
            ("ptau-sha256", bad, "ptau SHA-256 mismatch"),
        ]:
            rejects[field] = run(opts.prover, base | {field: value, "ptau": opts.ptau, "out": d / "unused"}, error)
        rejects["reuse-vk-sha256"] = run(opts.prover, saved | {"reuse-vk-sha256": bad, "out": d / "unused"}, "saved keys differ")
        offset = 12
        while offset < len(buf):
            section, length = struct.unpack_from("<IQ", buf, offset)
            offset += 12
            if section == 12:
                break
            offset += length
        if section != 12:
            raise ValueError("fixture lacks prepared table")
        offset += (255 + 10) * 96
        first = bytes(buf[offset:offset + 96])
        buf[offset:offset + 96] = buf[offset + 96:offset + 192]
        buf[offset + 96:offset + 192] = first
        swapped = d / "swapped.ptau"
        swapped.write_bytes(buf)
        rejects["prepared_table_order"] = run(
            opts.prover, base | {"ptau": swapped, "ptau-sha256": hashlib.sha256(buf).hexdigest(), "out": d / "unused"},
            "fails IFFT consistency")
        print(json.dumps({"verified_from_setup": True, "verified_from_pinned_key_cache": True,
                          "inert_rejections": rejects}, indent=2))


if __name__ == "__main__":
    main()
