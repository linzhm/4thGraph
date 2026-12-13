"""Compile the fixed-VK, one-input BW6-761 Groth16 Forth template and WASM reactor."""

import argparse
from functools import cache
from hashlib import sha256
from math import gcd
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from fourthgraph.bsv.artifacts import script_listing
from fourthgraph.bsv.evaluate import ScriptError, evaluate as evaluate_script
from fourthgraph.bsv.script import decode_num
from fourthgraph.compiler.script_builder import ScriptBuilder, build_word
from fourthgraph.compiler.source import evaluate
from fourthgraph.workflow.project_contract import ABI as PROJECT_ABI

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parents[1]
FORTH = PROJECT / "forth"
PROFILE = "groth16-bw6-761-fixed-1-no-commitments-v1"
RUNTIME_PROFILE = "groth16-bw6-761-runtime-1-no-commitments-v1"
RUNTIME_RELEASE = "0.4.0"
RESIDUE_PROFILE = "groth16-bw6-761-runtime-1-residue-no-commitments-v1"
RESIDUE_RELEASE = "0.5.0"
RUNTIME_PROFILES = (RUNTIME_PROFILE, RESIDUE_PROFILE)
ABI = "4thgraph.groth16-template/1"
POINTS = ("alpha", "beta", "gamma", "delta", "ic0", "ic1")
BASE_LAYOUT = "tate"
FUSED_LAYOUT = "folded-shared-signed-fused-tate"
FOLDED_ENTRIES = {
    "folded-tate": "folded-sequential-proof",
    "folded-shared-tate": "folded-shared-proof",
    "folded-shared-signed-tate": "folded-shared-signed-proof",
    FUSED_LAYOUT: "folded-shared-fused-proof",
}
LAYOUTS = (BASE_LAYOUT, *FOLDED_ENTRIES)
BASE_FINAL_POWER = "binary"
FINAL_ENTRIES = {
    BASE_FINAL_POWER: "folded-finish",
    "frobenius-joint": "folded-joint-finish",
    "frobenius-window2": "folded-window-finish",
}
FINAL_POWERS = tuple(FINAL_ENTRIES)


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


def bytes_window_at(raw, index, width):
    return (int.from_bytes(raw, "big") >> index) & ((1 << width) - 1)


VOCABULARY = {
    "bytes-bit-length": build_word("bytes", "cell", bytes_bit_length),
    "bytes-bit": build_word("bytes cell", "cell", bytes_bit),
    "bytes-naf-digit": build_word("bytes cell", "cell", bytes_naf_digit),
    "bytes-window-at": build_word("bytes cell cell", "cell", bytes_window_at),
}


def folded_core(compiler, entry, prime, final_power):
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
    return compiler.emit(FINAL_ENTRIES[final_power], script)


def validate_final_power(compiler, p, r):
    coefficients = [evaluate(compiler.words[name])[0] for name in ("bw6-joint-a", "bw6-joint-b")]
    a, b = (int.from_bytes(raw, "big") for raw in coefficients)
    if not 0 < a < (1 << 572) or b.bit_length() != 573:
        raise ValueError("invalid leading digit for the BW6 joint hard power")
    phi = p * p - p + 1
    h, remainder = divmod(phi, r)
    if remainder or gcd(b * p - a, phi) != h:
        raise ValueError("joint hard power has the wrong kernel")


def key_bindings(vk):
    if not isinstance(vk, dict) or set(vk) != set(POINTS):
        raise ValueError("expected the six affine points of a conventional one-input Groth16 VK")
    bindings = {}
    for name in POINTS:
        coords = vk[name]
        if not isinstance(coords, list) or len(coords) != 2:
            raise ValueError(f"expected affine coordinates for {name}")
        for axis, coord in zip(("x", "y"), coords, strict=True):
            bindings[f"{name}-{axis}"] = decode_hex(coord, 96)
    return bindings


def validate_short_schedule(compiler, p, r):
    def constant(name):
        return evaluate(compiler.words[name])[0]

    seed = 9586122913090633729
    n, m = seed + 1, seed**3 - seed**2 - seed
    encoded = constant("short-seed-digits")
    if len(encoded) != 188 or int.from_bytes(constant("short-frobenius-x"), "big") != pow(
        int.from_bytes(constant("bw6-rho1"), "big"), -2, p
    ):
        raise ValueError("unexpected short Miller schedule or twist coefficient")
    # The leading digit is +3 and the omitted terminal vertical is -3.
    encoded += bytes((1,))
    a, b = 0, 1
    for i, code in enumerate(encoded):
        digit = code - 4
        if digit not in (-3, -1, 0, 1, 3):
            raise ValueError("invalid short Miller digit")
        a, b = 2 * a, 2 * b
        doubled = (a + p * b) % r
        step = (digit if abs(digit) == 1 else (digit // 3) * p) % r
        if not doubled or (step and doubled == step):
            raise ValueError("exceptional short Miller tangent or chord")
        if bool(step and (doubled + step) % r == 0) != (i == len(encoded) - 1):
            raise ValueError("unexpected short Miller vertical line")
        if abs(digit) == 1:
            a += digit
        elif digit:
            b += digit // 3
    quotient, remainder = divmod(n + p * m, r)
    # Nondegeneracy of h(T)=n+mT on the Frobenius-p subgroup, with k=6.
    multiplier = 6 * pow(p, 5, r) * quotient - ((p**6 - 1) // r) * m
    if (a, b) != (n, m) or remainder or gcd(multiplier, r) != 1:
        raise ValueError("degenerate short pairing relation")
    return n + p * m


def residue_witness_power(p, r, exponent):
    quotient_order = p**3 + 1
    kernel, remainder = divmod(quotient_order, r)
    if remainder or gcd(exponent, quotient_order) != r or gcd(exponent, kernel) != 1:
        raise ValueError("residue exponent has the wrong image in Fp6*/Fp3*")
    power = (-pow(exponent, -1, kernel)) % kernel
    if power.bit_length() != 1902:
        raise ValueError("residue witness power has an unexpected width")
    return power.to_bytes((power.bit_length() + 7) // 8, "big")


def compile_runtime_template(spec, *, optimize, extra_artifacts=None):
    if set(spec) != {"profile", "verification_key"}:
        raise ValueError("runtime-input build takes a verification_key and no public statement")
    residue = spec["profile"] == RESIDUE_PROFILE
    bindings = key_bindings(spec["verification_key"])
    compiler = ScriptBuilder.from_file(
        FORTH / ("runtime-residue.fth" if residue else "runtime-input.fth"), optimize=optimize,
        # The imported fixed-statement words declare this slot. This profile never emits them.
        bindings=bindings | {"public-scalar": bytes(48)},
        vocabulary=VOCABULARY | {"bytes-at": build_word("bytes cell", "cell", lambda raw, index: raw[index])},
    )
    prime, = evaluate(compiler.words["bw6-prime"])
    r_minus_one, = evaluate(compiler.words["bw6-r-minus-one"])
    p = int.from_bytes(prime, "big")
    r = int.from_bytes(r_minus_one, "big") + 1
    if any(int.from_bytes(raw, "big") >= p for raw in bindings.values()):
        raise InvalidFixedKey("verification-key coordinate is outside the base field")
    short_exponent = validate_short_schedule(compiler, p, r)
    if residue:
        witness_power = residue_witness_power(p, r, short_exponent)
    else:
        validate_final_power(compiler, p, r)
    try:
        coords, alt = evaluate_script(compiler.emit("runtime-fixed-factor"))
    except ScriptError as error:
        raise InvalidFixedKey("fixed VK failed curve or subgroup validation") from error
    values = [decode_num(coord) for coord in coords]
    if len(values) != 6 or alt or not any(values) or any(not 0 <= v < p for v in values):
        raise RuntimeError("invalid Forth fixed pairing output")
    def with_fixed_factor(entry):
        code = compiler.emit(entry)
        for value in values:
            code = compiler.emit("push-fixed-coefficient", code, value.to_bytes(96, "big"))
        return code

    if residue:
        core = compiler.emit("runtime-residue-finish", with_fixed_factor("runtime-residue-pairings"))
        if extra_artifacts is not None:
            extra_artifacts["prepare-residue.script"] = compiler.emit(
                "runtime-residue-witness", with_fixed_factor("runtime-proof-pairings"), witness_power,
            )
    else:
        core = compiler.emit("folded-window-finish", with_fixed_factor("runtime-proof-pairings"))
    semantics = {
        "abi": ABI, **spec, "release": RESIDUE_RELEASE if residue else RUNTIME_RELEASE, "script_era": "chronicle",
        "arithmetic_layout": "short-seed-tate", "final_power": "residue" if residue else "frobenius-window2",
        "public_input_arity": 1, "public_input_order": ["signal_0"],
        "public_input_encoding": "unsigned-fixed-width-48-byte-le",
        "scalar_field_modulus": r.to_bytes(48, "big").hex(), "base_field_modulus": prime.hex(),
        "proof_encoding": "ax-ay-bx-by-cx-cy/fixed-width-96-byte-le",
        "witness_layout": "single-push/public-input-then-proof", "core_sha256": digest(core),
    }
    if residue:
        semantics.update(residue_encoding="six-fp6-coefficients/fixed-width-96-byte-le",
                         residue_exponent=str(short_exponent), witness_layout="single-push/public-input-then-proof-then-residue")
    template_id = digest(canonical(semantics))
    lock = compiler.emit("bind-template", core, bytes.fromhex(template_id))
    return lock, {
        **semantics, "template_id": template_id, "script_sha256": digest(lock), "script_bytes": len(lock),
    }, compiler.formulas


def compile_template(spec, *, optimize=True, layout=BASE_LAYOUT, final_power=BASE_FINAL_POWER, extra_artifacts=None):
    if isinstance(spec, dict) and spec.get("profile") in RUNTIME_PROFILES:
        if (layout, final_power) != (BASE_LAYOUT, BASE_FINAL_POWER):
            raise ValueError("runtime-input profile fixes the arithmetic schedule")
        return compile_runtime_template(spec, optimize=optimize, extra_artifacts=extra_artifacts)
    if layout not in LAYOUTS:
        raise ValueError(f"unknown arithmetic layout {layout!r}")
    if final_power not in FINAL_POWERS or (layout == BASE_LAYOUT and final_power != BASE_FINAL_POWER):
        raise ValueError(f"unsupported final power {final_power!r} for {layout!r}")
    if not isinstance(spec, dict) or set(spec) != {"profile", "verification_key", "public_input"}:
        raise ValueError("expected a profile, verification_key, and fixed public_input")
    if spec["profile"] != PROFILE:
        raise ValueError(f"unsupported profile {spec['profile']!r}")
    bindings = key_bindings(spec["verification_key"])
    scalar = decode_hex(spec["public_input"], 48)
    bindings["public-scalar"] = scalar
    if final_power != BASE_FINAL_POWER:
        source = "final-power.fth"
    else:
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
    if final_power != BASE_FINAL_POWER:
        validate_final_power(compiler, p, r)
    if layout == BASE_LAYOUT:
        core = compiler.emit("verifier-core")
    else:
        core = folded_core(compiler, FOLDED_ENTRIES[layout], p, final_power)
    semantics = {
        "abi": ABI, **spec, "core_sha256": digest(core),
        "base_field_modulus": prime.hex(),
        "proof_encoding": "ax-ay-bx-by-cx-cy/fixed-width-96-byte-le",
    }
    if layout != BASE_LAYOUT:
        semantics["arithmetic_layout"] = layout
    if final_power != BASE_FINAL_POWER:
        semantics["final_power"] = final_power
    template_id = digest(canonical(semantics))
    lock = compiler.emit("bind-template", core, bytes.fromhex(template_id))
    descriptor = {
        **semantics,
        "template_id": template_id,
        "script_sha256": digest(lock),
        "script_bytes": len(lock),
    }
    return lock, descriptor, compiler.formulas


def write_project_manifest(bundle, descriptor):
    listing = bundle / "template.asm"
    with listing.open("w", encoding="utf-8") as stream:
        for op in script_listing((bundle / "template.script").read_bytes()):
            stream.write(f'{op["offset"]:06x}  {op["op"]} {op.get("data_hex", "")}'.rstrip() + "\n")
    cases = bundle / "cases.json"
    cases.write_bytes(canonical({"public_input_order": descriptor["public_input_order"],
                                 "packet_bytes": 1200, "replay": "reference/replay_v1.py"}))

    artifacts = {slot: {"file": name, "sha256": digest((bundle / name).read_bytes())}
                 for slot, name in (("script", "template.script"), ("template", "descriptor.json"),
                                    ("module", "verifier.wasm"), ("listing", "template.asm"),
                                    ("fixtures", "cases.json"), ("residue_helper", "prepare-residue.script"))}
    manifest = {
        "abi": PROJECT_ABI, "profile": descriptor["profile"], "template_version": descriptor["template_id"],
        "script_era": descriptor["script_era"], "vk_sha256": digest(canonical(descriptor["verification_key"])),
        "parameters": [], "optional_exports": ["build_script_pubkey"],
        "paths": {"verify": {"mode": 0x41, "script_code_offset": 0, "signatures": 0,
                             "authorizations": ["groth16-proof-packet"]}},
        **artifacts,
    }
    (bundle / "manifest.json").write_bytes(canonical(manifest))


def build(spec, output, *, optimize=True, script_only=False, project_abi=False, layout=BASE_LAYOUT, final_power=BASE_FINAL_POWER):
    if project_abi and (script_only or not isinstance(spec, dict) or spec.get("profile") != RESIDUE_PROFILE):
        raise ValueError("the project ABI requires the single-input residue profile and a WASM reactor")
    extra_artifacts = {}
    lock, descriptor, formulas = compile_template(
        spec, optimize=optimize, layout=layout, final_power=final_power, extra_artifacts=extra_artifacts,
    )
    if not script_only and 2 * len(lock) + 4096 > (8 << 20):
        raise ValueError("template exceeds the JSON reactor limit; use --script-only")
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(dir=output.parent) as scratch:
        scratch = Path(scratch)
        (scratch / "template.script").write_bytes(lock)
        (scratch / "descriptor.json").write_bytes(canonical(descriptor))
        for name, artifact in extra_artifacts.items():
            (scratch / name).write_bytes(artifact)
        if not script_only:
            source = {RUNTIME_PROFILE: "runtime/main.go", RESIDUE_PROFILE: "residue/main.go"}.get(spec["profile"], "main.go")
            if project_abi:
                source = "residue-v1/main.go"
            (scratch / "main.go").write_bytes((PROJECT / "contract" / source).read_bytes())
            env = dict(os.environ, GOOS="wasip1", GOARCH="wasm", CGO_ENABLED="0", GOTOOLCHAIN="local",
                       GOWORK="off", GOPROXY="off")
            env.setdefault("GOCACHE", str(ROOT / "workspace/go-cache"))
            subprocess.run([os.environ.get("GO", "go"), "build", "-trimpath", "-buildvcs=false",
                            "-buildmode=c-shared", "-ldflags=-s -w -buildid=", "-o", str(scratch / "verifier.wasm"),
                            str(scratch / "main.go")], cwd=ROOT / "sdk/go", env=env, check=True)
        bundle = scratch / "bundle"
        bundle.mkdir()
        for name in ("template.script", "descriptor.json", "verifier.wasm", *extra_artifacts):
            if (scratch / name).exists():
                (scratch / name).rename(bundle / name)
        if project_abi:
            write_project_manifest(bundle, descriptor)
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
    parser.add_argument("--final-power", choices=FINAL_POWERS, default=BASE_FINAL_POWER)
    packaging = parser.add_mutually_exclusive_group()
    packaging.add_argument("--script-only", action="store_true")
    packaging.add_argument("--project-abi", action="store_true", help="package the residue profile using the project contract ABI")
    args = parser.parse_args()
    print(json.dumps(build(json.loads(args.spec.read_bytes()), args.output, optimize=not args.baseline,
                           script_only=args.script_only, project_abi=args.project_abi, layout=args.layout,
                           final_power=args.final_power), sort_keys=True))


if __name__ == "__main__":
    main()
