"""Compile the fixed-VK, one-input BW6-761 Groth16 Forth template and WASM reactor."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from fourthgraph.compiler.script_builder import ScriptBuilder, build_word
from fourthgraph.compiler.source import evaluate

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parents[1]
FORTH = PROJECT / "forth"
PROFILE = "groth16-bw6-761-fixed-1-no-commitments-v1"
ABI = "4thgraph.groth16-template/1"
POINTS = ("alpha", "beta", "gamma", "delta", "ic0", "ic1")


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


VOCABULARY = {
    "bytes-bit-length": build_word("bytes", "cell", bytes_bit_length),
    "bytes-bit": build_word("bytes cell", "cell", bytes_bit),
}


def compile_template(spec, *, optimize=True):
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
    compiler = ScriptBuilder.from_file(FORTH / "verifier.fth", bindings=bindings,
                                       optimize=optimize, vocabulary=VOCABULARY)
    prime, = evaluate(compiler.words["bw6-prime"])
    r_minus_one, = evaluate(compiler.words["bw6-r-minus-one"])
    p = int.from_bytes(prime, "big")
    r = int.from_bytes(r_minus_one, "big") + 1
    if int.from_bytes(scalar, "big") >= r:
        raise ValueError("public input is outside the scalar field")
    if any(int.from_bytes(raw, "big") >= p for name, raw in bindings.items() if name != "public-scalar"):
        raise ValueError("verification-key coordinate is outside the base field")
    core = compiler.emit("verifier-core")
    semantics = {
        "abi": ABI, **spec, "core_sha256": digest(core),
        "base_field_modulus": prime.hex(),
        "proof_encoding": "ax-ay-bx-by-cx-cy/fixed-width-96-byte-le",
    }
    template_id = digest(canonical(semantics))
    lock = compiler.emit("bind-template", core, bytes.fromhex(template_id))
    descriptor = {
        **semantics,
        "template_id": template_id,
        "script_sha256": digest(lock),
        "script_bytes": len(lock),
    }
    return lock, descriptor, compiler.formulas


def build(spec, output, *, optimize=True, script_only=False):
    lock, descriptor, formulas = compile_template(spec, optimize=optimize)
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
    parser.add_argument("--script-only", action="store_true")
    args = parser.parse_args()
    print(json.dumps(build(json.loads(args.spec.read_bytes()), args.output, optimize=not args.baseline,
                           script_only=args.script_only), sort_keys=True))


if __name__ == "__main__":
    main()
