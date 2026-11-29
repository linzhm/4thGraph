"""Compile the fixed-VK, one-input BW6-761 Groth16 Forth template and WASM reactor."""

import argparse
from functools import cache
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from fourthgraph.bsv.evaluate import ScriptError, evaluate as evaluate_script
from fourthgraph.bsv.script import decode_num
from fourthgraph.compiler.script_builder import ScriptBuilder, build_word
from fourthgraph.compiler.source import evaluate

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parents[1]
FORTH = PROJECT / "forth"
PROFILE = "groth16-bw6-761-fixed-1-no-commitments-v1"
ABI = "4thgraph.groth16-template/1"
POINTS = ("alpha", "beta", "gamma", "delta", "ic0", "ic1")
BASE_LAYOUT = "tate"
FOLDED_ENTRIES = {
    "folded-tate": "folded-sequential-proof",
    "folded-shared-tate": "folded-shared-proof",
    "folded-shared-signed-tate": "folded-shared-signed-proof",
    "folded-shared-signed-fused-tate": "folded-shared-fused-proof",
}
LAYOUTS = (BASE_LAYOUT, *FOLDED_ENTRIES)


class InvalidFixedKey(ValueError):
    """The Forth key validation rejected a fixed verification-key point."""


def digest(raw):
    return sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")


def decode_hex(text, size):
    if not isinstance(text, str) or len(text) != size * 2:
        raise ValueError(f"expected {size} bytes of lowercase hexadecimal")
    raw = bytes.fromhex(text)
    if raw.hex() != text:
        raise ValueError("noncanonical hexadecimal")
    return raw


def bytes_bit_length(raw):
    return int.from_bytes(raw, "big").bit_length()


def bytes_bit(raw, index):
    """Read remaining exponent bits in descending significance after the leading one."""
    shift = bytes_bit_length(raw) - 2 - index
    if shift < 0:
        raise ValueError("exponent bit index out of bounds")
    return int.from_bytes(raw, "big") >> shift & 1


def naf_digits(raw):
    """Return signed digits from most significant to least significant."""
    value = int.from_bytes(raw, "big")
    digits = []
    while value:
        digit = 2 - value % 4 if value & 1 else 0
        digits.append(digit)
        value = (value - digit) // 2
    return tuple(reversed(digits))


@cache
def checked_miller_digits(raw):
    """Validate the signed r-1 schedule against the incomplete line formulas."""
    digits = naf_digits(raw)
    scalar = int.from_bytes(raw, "big")
    order = scalar + 1
    if len(digits) != 378 or digits[0] != 1:
        raise ValueError("unexpected signed Miller schedule")
    prefix = 1
    for digit in digits[1:]:
        doubled = (2 * prefix) % order
        if not doubled or (digit and doubled in (1, order - 1)):
            raise ValueError("signed Miller schedule contains an exceptional point")
        prefix = doubled + digit
    if prefix != scalar:
        raise ValueError("signed Miller schedule does not compute r-1")
    return digits


def bytes_naf_digit(raw, index):
    return checked_miller_digits(raw)[index + 1]


VOCABULARY = {
    "bytes-bit-length": build_word("bytes", "cell", bytes_bit_length),
    "bytes-bit": build_word("bytes cell", "cell", bytes_bit),
    "bytes-naf-digit": build_word("bytes cell", "cell", bytes_naf_digit),
}


def folded_core(compiler, entry, prime):
    # Derive the factor by evaluating Forth-compiled arithmetic on the public key and scalar.
    try:
        coordinates, alt = evaluate_script(compiler.emit("fixed-miller-factor"))
    except ScriptError as error:
        raise InvalidFixedKey("fixed VK failed curve or subgroup validation") from error
    values = [decode_num(coord) for coord in coordinates]
    if len(values) != 6 or alt or not any(values) or any(not 0 <= value < prime for value in values):
        raise RuntimeError("Forth fixed pairing returned an invalid field element")
    script = compiler.emit(entry)
    for value in values:
        script = compiler.emit("push-fixed-coefficient", script, value.to_bytes(96, "big"))
    return compiler.emit("folded-finish", script)


def compile_template(spec, *, optimize=True, layout=BASE_LAYOUT):
    if layout not in LAYOUTS:
        raise ValueError(f"unknown arithmetic layout {layout!r}")
    if not isinstance(spec, dict) or set(spec) != {"profile", "verification_key", "public_input"}:
        raise ValueError("expected a profile, verification_key, and fixed public_input")
    if spec["profile"] != PROFILE:
        raise ValueError(f"unsupported profile {spec['profile']!r}")
    vk = spec["verification_key"]
    if not isinstance(vk, dict) or set(vk) != set(POINTS):
        raise ValueError("expected the six affine points of a conventional one-input Groth16 VK")
    bindings = {}
    for name in POINTS:
        coords = vk[name]
        if not isinstance(coords, list) or len(coords) != 2:
            raise ValueError(f"expected affine coordinates for {name}")
        for axis, coord in zip(("x", "y"), coords, strict=True):
            bindings[f"{name}-{axis}"] = decode_hex(coord, 96)
    scalar = decode_hex(spec["public_input"], 48)
    bindings["public-scalar"] = scalar
    source = "verifier.fth" if layout == BASE_LAYOUT else "folded.fth"
    compiler = ScriptBuilder.from_file(FORTH / source, bindings=bindings,
                                       optimize=optimize, vocabulary=VOCABULARY)
    prime, = evaluate(compiler.words["bw6-prime"])
    r_minus_one, = evaluate(compiler.words["bw6-r-minus-one"])
    p = int.from_bytes(prime, "big")
    r = int.from_bytes(r_minus_one, "big") + 1
    if int.from_bytes(scalar, "big") >= r:
        raise ValueError("public input is outside the scalar field")
    if any(int.from_bytes(raw, "big") >= p for name, raw in bindings.items() if name != "public-scalar"):
        raise ValueError("verification-key coordinate is outside the base field")
    if layout == BASE_LAYOUT:
        core = compiler.emit("verifier-core")
    else:
        core = folded_core(compiler, FOLDED_ENTRIES[layout], p)
    semantics = {
        "abi": ABI, **spec, "core_sha256": digest(core),
        "base_field_modulus": prime.hex(),
        "proof_encoding": "ax-ay-bx-by-cx-cy/fixed-width-96-byte-le",
    }
    if layout != BASE_LAYOUT:
        semantics["arithmetic_layout"] = layout
    template_id = digest(canonical(semantics))
    lock = compiler.emit("bind-template", core, bytes.fromhex(template_id))
    descriptor = {
        **semantics,
        "template_id": template_id,
        "script_sha256": digest(lock),
        "script_bytes": len(lock),
    }
    return lock, descriptor, compiler.formulas


def build(spec, output, *, optimize=True, script_only=False, layout=BASE_LAYOUT):
    lock, descriptor, formulas = compile_template(spec, optimize=optimize, layout=layout)
    if not script_only and 2 * len(lock) + 4096 > (8 << 20):
        raise ValueError("template exceeds the JSON reactor limit; use --script-only")
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(dir=output.parent) as scratch:
        scratch = Path(scratch)
        (scratch / "template.script").write_bytes(lock)
        (scratch / "descriptor.json").write_bytes(canonical(descriptor))
        if not script_only:
            (scratch / "main.go").write_bytes((PROJECT / "contract/main.go").read_bytes())
            env = dict(os.environ, GOOS="wasip1", GOARCH="wasm", CGO_ENABLED="0", GOTOOLCHAIN="local",
                       GOWORK="off", GOPROXY="off")
            env.setdefault("GOCACHE", str(ROOT / "workspace/go-cache"))
            subprocess.run([os.environ.get("GO", "go"), "build", "-trimpath", "-buildvcs=false",
                            "-buildmode=c-shared", "-ldflags=-s -w -buildid=", "-o", str(scratch / "verifier.wasm"),
                            str(scratch / "main.go")], cwd=ROOT / "sdk/go", env=env, check=True)
        bundle = scratch / "bundle"
        bundle.mkdir()
        for name in ("template.script", "descriptor.json", "verifier.wasm"):
            if (scratch / name).exists():
                (scratch / name).rename(bundle / name)
        bundle.rename(output)
    return {
        "template_id": descriptor["template_id"],
        "lock_bytes": len(lock),
        "script_sha256": descriptor["script_sha256"],
        "optimized": optimize,
        "formulas": {name: {"selected": record["selected"], "candidate_bytes": record["candidates"]}
                     for name, record in formulas.items()},
        "artifacts": {path.name: {"bytes": path.stat().st_size, "sha256": digest(path.read_bytes())}
                      for path in sorted(output.iterdir())},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--layout", choices=LAYOUTS, default=BASE_LAYOUT)
    parser.add_argument("--script-only", action="store_true")
    args = parser.parse_args()
    print(json.dumps(build(json.loads(args.spec.read_bytes()), args.output, optimize=not args.baseline,
                           script_only=args.script_only, layout=args.layout), sort_keys=True))


if __name__ == "__main__":
    main()
