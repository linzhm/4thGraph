"""Strict BLS12-377 Groth16 input and witness encoding."""

from functools import lru_cache
from itertools import chain
from math import gcd
import json

from fourthgraph.verification.bls12381.verifier import FIELD_BYTES, PACKET_BYTES, Proof, VerificationKey

from .field import HOST, ONE12, Q, R, SEED, SEED_BITS, Curve377

PROFILE = "groth16-bls12-377-fixed-statement-chronicle-v1"
PUBLIC_PROFILE = "groth16-bls12-377-fixed-vk-chronicle-v1"
PUBLIC_RELEASE = "0.5.0"
PUBLIC_CODEC = "unsigned-fr-le32"
SCALAR_BYTES = (R.bit_length() + 7) // 8
CLAIM_PACKET_BYTES = PACKET_BYTES + 2 * FIELD_BYTES
MAX_PUBLIC_INPUTS = 8
QUOTIENT_ORDER = Q**6 + 1
# The positive seed gives an extra factor of two here. Test in the quotient
# by the unique order-two coset w*Fp6 as well; r is odd so the r-part survives.
if gcd(SEED - Q, QUOTIENT_ORDER) != 2 * R:
    raise ArithmeticError("BLS12-377 residue exponent has the wrong image")
RESIDUE_ORDER = QUOTIENT_ORDER // (2 * R)
RESIDUE_EXPONENT = -pow(SEED - Q, -1, RESIDUE_ORDER) % RESIDUE_ORDER
G1 = Curve377(HOST)
G2 = Curve377(HOST, twist=True)


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def unique_fields(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate Groth16 document field")
    return value


def element(value, modulus):
    if (
        not isinstance(value, str) or len(value) > len(str(modulus))
        or not value.isascii() or not value.isdecimal()
        or (len(value) != 1 and value.startswith("0"))
        or int(value) >= modulus
    ):
        raise ValueError("noncanonical BLS12-377 field element")
    return int(value)


def document(raw, fields):
    value = json.loads(raw, object_pairs_hook=unique_fields)
    if not isinstance(value, dict) or value.get("profile") != PROFILE:
        raise ValueError(f"expected profile {PROFILE}")
    if value.keys() != fields | {"profile"}:
        raise ValueError("unsupported or missing Groth16 fields")
    return value


def pair(value, decode):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError("expected an affine point or Fp2 coefficient pair")
    return tuple(decode(x) for x in value)


def fp(value):
    return element(value, Q)


def g1(point):
    return pair(point, fp)


def g2(point):
    return pair(point, lambda value: pair(value, fp))


def read_key(raw):
    value = document(raw, {"alpha", "beta", "gamma", "delta", "ic"})
    ic = value["ic"]
    if not isinstance(ic, list) or not ic:
        raise ValueError("verification key IC must include its constant point")
    return VerificationKey(
        g1(value["alpha"]), g2(value["beta"]), g2(value["gamma"]), g2(value["delta"]),
        tuple(None if point is None else g1(point) for point in ic),
    )


def read_proof(raw):
    value = document(raw, {"a", "b", "c"})
    return Proof(g1(value["a"]), g2(value["b"]), g1(value["c"]))


def read_public(raw):
    value = json.loads(raw)
    if not isinstance(value, list):
        raise ValueError("expected an ordered array of public scalars")
    return tuple(element(x, R) for x in value)


def canonical_key(key):
    def coords(value):
        if isinstance(value, tuple):
            return [coords(child) for child in value]
        return None if value is None else str(value)

    return canonical_json({
        "profile": PROFILE, "alpha": coords(key.alpha), "beta": coords(key.beta),
        "gamma": coords(key.gamma), "delta": coords(key.delta), "ic": coords(key.ic),
    })


@lru_cache(maxsize=16)
def affine_lines(point):
    current = point
    steps = []
    for bit in SEED_BITS:
        current, line = G2.affine_line(current, current, doubling=True)
        lines = (line,)
        if bit == "1":
            current, line = G2.affine_line(current, point, doubling=False)
            lines += (line,)
        steps.append(lines)
    return tuple(steps)


def miller_product(pairs):
    active = [(point, affine_lines(twist)) for point, twist in pairs if point is not None]
    accumulator = ONE12
    for step in range(len(SEED_BITS)):
        accumulator = HOST.square12(accumulator)
        for point, lines in active:
            for intercept, slope in lines[step]:
                accumulator = HOST.mul_line(accumulator, HOST.evaluated_line(point, intercept, slope))
    return accumulator


def linear_combination(key, public):
    if len(key.ic) != len(public) + 1 or any(type(x) is not int or not 0 <= x < R for x in public):
        raise ValueError("public inputs do not match verification key IC")
    vk_x = key.ic[0]
    for scalar, point in zip(public, key.ic[1:], strict=True):
        vk_x = G1.add_host(vk_x, G1.mul_host(point, scalar))
    return vk_x


@lru_cache(maxsize=8)
def validate_key(key):
    for point in (key.alpha, *key.ic):
        if point is not None:
            G1.require_host(point)
    for point in (key.beta, key.gamma, key.delta):
        G2.require_host(point)


@lru_cache(maxsize=8)
def prepare_key(key, public):
    validate_key(key)
    vk_x = linear_combination(key, public)
    minus_vk_x = None if vk_x is None else G1.negate(vk_x)
    fixed = miller_product(((G1.negate(key.alpha), key.beta), (minus_vk_x, key.gamma)))
    return fixed, affine_lines(key.delta)


def public_arity(key):
    arity = len(key.ic) - 1
    if not 1 <= arity <= MAX_PUBLIC_INPUTS:
        raise ValueError(f"fixed-VK profile requires 1 to {MAX_PUBLIC_INPUTS} ordered public inputs")
    if any(point is None for point in key.ic[1:]):
        raise ValueError("fixed-VK profile requires a nonidentity IC point for each public input")
    return arity


@lru_cache(maxsize=8)
def prepare_public_key(key):
    public_arity(key)
    validate_key(key)
    fixed = miller_product(((G1.negate(key.alpha), key.beta),))
    return fixed, affine_lines(key.delta), affine_lines(key.gamma)


def encode_limbs(limbs):
    return b"".join(HOST.fp.reduce(limb).to_bytes(FIELD_BYTES, "little") for limb in limbs)


def proof_packet(key, public, proof):
    """Compute an untrusted residue hint off-chain and serialize it with A, B, C."""
    G1.require_host(proof.a)
    G1.require_host(proof.c)
    G2.require_host(proof.b)
    fixed, _ = prepare_key(key, public)
    variable = miller_product(((proof.a, proof.b), (G1.negate(proof.c), key.delta)))
    product = HOST.mul12(variable, fixed)
    hint = HOST.power12(product, RESIDUE_EXPONENT)
    factor = HOST.mul12(HOST.power12(hint, SEED), HOST.conjugate12(HOST.frobenius12(hint)))
    even, odd = HOST.mul12(product, factor)
    if bool(any(chain.from_iterable(odd))) == bool(any(chain.from_iterable(even))):
        raise ValueError("Groth16 proof does not match the BLS12-377 statement")
    return encode_limbs((*proof.a, *proof.b[0], *proof.b[1], *proof.c,
                         *chain.from_iterable(chain.from_iterable(hint))))


def public_proof_packet(key, public, proof):
    """Append the affine MSM claim and the ordered canonical Fr scalars."""
    public_arity(key)
    packet = proof_packet(key, public, proof)
    claim = linear_combination(key, public)
    scalars = b"".join(value.to_bytes(SCALAR_BYTES, "little") for value in public)
    return packet + encode_limbs((0, 0) if claim is None else claim) + scalars
