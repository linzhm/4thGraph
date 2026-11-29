"""Compile a BLS12-381 Groth16 verifier specialized by public input source."""

import argparse
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from itertools import chain
import json
from pathlib import Path

from fourthgraph.compiler.source import PROJECT_NAME
from fourthgraph.workflow.protocol import (
    FLAG, OUTPUTS_HASH, artifact_digest, authorize, begin, check_field, finish, is_compressed_public_key,
)
from fourthgraph.bsv.script import asm, number, push
from fourthgraph.bsv.transaction import Output

from .field import BETA, FP2_RULES, HOST, ONE12, PSI_X, PSI_Y, Q, R, U, HostField, ScriptField, Tower

FIELD_BYTES = 48
PACKET_BYTES = (8 + 12) * FIELD_BYTES
SEED_BITS = bin(U)[3:]
AFFINE_BYTES = 2 * FIELD_BYTES
G1_PREIMAGE_BYTES = 2 * AFFINE_BYTES
G1_EFFECTIVE_COFACTOR = U + 1  # RFC 9380, section 8.8.1.
INFINITY = (0, 1, 0)
_FIXED_WITNESS = object()

# In Fp12*/Fp6*, f has trivial final exponentiation iff it is an R-th power.
# Q + U has gcd R with Q**6 + 1. A valid f admits nonzero z with f*z**(Q+U)
# in Fp6*. Invert the exponent on the R-th powers when constructing z.
QUOTIENT_ORDER = Q**6 + 1
RESIDUE_EXPONENT = -(pow(Q + U, -1, QUOTIENT_ORDER // R)) % (QUOTIENT_ORDER // R)


@dataclass(frozen=True)
class VerificationKey:
    alpha: tuple
    beta: tuple
    gamma: tuple
    delta: tuple
    ic: tuple


@dataclass(frozen=True)
class Proof:
    a: tuple
    b: tuple
    c: tuple


@dataclass(frozen=True)
class Dynamic:
    """An unsigned spend-time scalar, optionally restricted below Fr."""

    bits: int = R.bit_length()
    maximum: int | None = None

    def __post_init__(self):
        if type(self.bits) is not int or not 1 <= self.bits <= R.bit_length():
            raise ValueError(f"dynamic scalar width must be in [1, {R.bit_length()}]")
        if self.maximum is not None and (type(self.maximum) is not int
                                         or not 0 <= self.maximum < R
                                         or self.bits != max(1, self.maximum.bit_length())):
            raise ValueError("dynamic scalar maximum is outside its width or the scalar field")

    @property
    def width(self):
        return (self.bits + 7) // 8

    @property
    def limit(self):
        return min(1 << self.bits, R) if self.maximum is None else self.maximum + 1

    def configuration(self):
        return {"bits": self.bits} if self.maximum is None else {"max": str(self.maximum)}


def element(value, modulus):
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= len(str(modulus)):
        value = int(value) if value == "0" or value[0] != "0" else None
    if type(value) is not int or not 0 <= value < modulus:
        raise ValueError("noncanonical BLS12-381 field element")
    return value


def document(raw):
    value = json.loads(raw)
    if not isinstance(value, dict) or value.get("protocol") != "groth16" or value.get("curve") != "bls12381":
        raise ValueError("expected a snarkjs BLS12-381 Groth16 artifact")
    return value


def g1(point, *, allow_identity=False):
    if not isinstance(point, list) or len(point) != 3:
        raise ValueError("expected a snarkjs affine G1 point")
    x, y, z = (element(coord, Q) for coord in point)
    if z == 0 and allow_identity and (x, y) == (0, 1):
        return None
    if z != 1:
        raise ValueError("expected a finite snarkjs affine G1 point")
    return x, y


def g2(point):
    if (not isinstance(point, list) or len(point) != 3
            or any(not isinstance(pair, list) or len(pair) != 2 for pair in point)):
        raise ValueError("expected a snarkjs affine G2 point")
    x, y, z = (tuple(element(coord, Q) for coord in pair) for pair in point)
    if z != (1, 0):
        raise ValueError("expected a finite snarkjs affine G2 point")
    return x, y


def read_key(raw):
    value = document(raw)
    count = value["nPublic"]
    if type(count) is not int or count < 0 or not isinstance(value["IC"], list) or len(value["IC"]) != count + 1:
        raise ValueError("verification key IC does not match its public input count")
    return VerificationKey(g1(value["vk_alpha_1"]), g2(value["vk_beta_2"]), g2(value["vk_gamma_2"]),
                           g2(value["vk_delta_2"]), tuple(g1(point, allow_identity=True) for point in value["IC"]))


def read_proof(raw):
    value = document(raw)
    return Proof(g1(value["pi_a"]), g2(value["pi_b"]), g1(value["pi_c"]))


def public_signals(raw):
    values = json.loads(raw)
    if not isinstance(values, list):
        raise ValueError("expected an array of public scalars")
    return tuple(element(value, R) for value in values)


def input_sources(raw):
    """Decode an ordered JSON array of fixed values, nulls, widths, or inclusive bounds."""
    values = json.loads(raw)
    if not isinstance(values, list):
        raise ValueError("expected an array of public input sources")
    sources = []
    for value in values:
        if value is None:
            sources.append(Dynamic())
        elif isinstance(value, dict) and value.keys() == {"bits"}:
            sources.append(Dynamic(value["bits"]))
        elif isinstance(value, dict) and value.keys() == {"max"}:
            maximum = element(value["max"], R)
            sources.append(Dynamic(max(1, maximum.bit_length()), maximum))
        else:
            sources.append(element(value, R))
    return tuple(sources)


def dynamic_slots(sources):
    return tuple((index, source) for index, source in enumerate(sources) if isinstance(source, Dynamic))


def public_packet(sources, signals):
    """Validate slot order and encode just the spend-time values."""
    if len(sources) != len(signals):
        raise ValueError("public signals do not match the configured input count")
    encoded = bytearray()
    for index, (source, value) in enumerate(zip(sources, signals, strict=True)):
        if type(value) is not int or not 0 <= value < R:
            raise ValueError(f"noncanonical public scalar at index {index}")
        if isinstance(source, Dynamic):
            if value >= source.limit:
                raise ValueError(f"public scalar at index {index} exceeds the configured bound")
            encoded.extend(value.to_bytes(source.width, "little"))
        elif value != source:
            raise ValueError(f"public scalar at index {index} differs from the fixed value")
    return bytes(encoded)


class Curve:
    order = R
    label = "BLS12-381"
    base_coefficient = 4
    twist_coefficient = (4, 4)

    def __init__(self, tower, *, twist=False):
        self.twist = twist
        self.tower = tower
        fp = tower.fp
        self.add, self.sub, self.mul, self.square, self.reduce, self.scale = (
            (tower.add2, tower.sub2, tower.mul2, tower.square2, tower.reduce2, tower.scale2)
            if twist else (fp.add, fp.sub, fp.mul, lambda x: fp.mul(x, x), fp.reduce, fp.mul)
        )
        self.zero, self.one, self.b = ((0, 0), (1, 0), self.twist_coefficient) if twist else (0, 1, self.base_coefficient)

    def negate(self, point):
        return point[0], self.sub(self.zero, point[1])

    def equation(self, point):
        x, y = point
        return self.sub(self.square(y), self.add(self.mul(self.square(x), x), self.b))

    def double(self, point, *, reduce_coordinates=True, z_scale=2):
        x, y, z = point
        xx, yy = self.square(x), self.square(y)
        slope = self.scale(xx, 3)
        s = self.scale(self.mul(x, yy), 4)
        x3 = self.sub(self.square(slope), self.scale(s, 2))
        y3 = self.sub(self.mul(slope, self.sub(s, x3)), self.scale(self.square(yy), 8))
        z3 = self.scale(self.mul(y, z), z_scale)
        doubled = x3, y3, z3
        return (tuple(map(self.reduce, doubled)) if reduce_coordinates else doubled), slope, yy

    def add_mixed(self, point, affine):
        x, y, z = point
        ax, ay = affine
        zz = self.square(z)
        h = self.sub(self.mul(ax, zz), x)
        slope = self.sub(self.mul(ay, self.mul(zz, z)), y)
        hh = self.square(h)
        hhh, v = self.mul(h, hh), self.mul(x, hh)
        x3 = self.sub(self.sub(self.square(slope), hhh), self.scale(v, 2))
        y3 = self.sub(self.mul(slope, self.sub(v, x3)), self.mul(y, hhh))
        return (self.reduce(x3), self.reduce(y3), self.mul(z, h)), slope

    def affine_line(self, point, other, *, doubling):
        # Precomputation and witness construction run over host field elements.
        x, y = point
        ax, ay = other
        if doubling:
            numerator, denominator = self.scale(self.square(x), 3), self.scale(y, 2)
        else:
            numerator, denominator = self.sub(ay, y), self.sub(ax, x)
        modulus = self.tower.fp.modulus
        if self.twist:
            a, b = denominator
            norm = (a*a - self.tower.quadratic_nonresidue * b*b) % modulus
            inverse = self.scale((a, -b), pow(norm, -1, modulus))
        else:
            inverse = pow(denominator, -1, modulus)
        slope = self.mul(numerator, inverse)
        x3 = self.sub(self.sub(self.square(slope), x), ax)
        y3 = self.sub(self.mul(slope, self.sub(x, x3)), y)
        return (x3, y3), (self.sub(self.mul(slope, x), y), slope)

    def add_host(self, point, other):
        if point is None:
            return other
        if other is None:
            return point
        if point[0] == other[0] and (point != other or point[1] == self.zero):
            return None
        return self.affine_line(point, other, doubling=point == other)[0]

    def mul_host(self, point, scalar):
        result = None
        for bit in bin(scalar)[2:]:
            result = self.add_host(result, result)
            if bit == "1":
                result = self.add_host(result, point)
        return result

    def require_host(self, point):
        if self.equation(point) != self.zero or self.mul_host(point, self.order) is not None:
            raise ValueError(f"point is outside the {self.label} prime-order subgroup")


def evaluated_line(tower, point, line):
    x, y = point
    intercept, slope = line
    return intercept, tower.scale2(slope, tower.fp.sub(0, x)), (y, 0)


def affine_lines(point):
    curve = Curve(HOST, twist=True)
    current = point
    for bit in SEED_BITS:
        current, line = curve.affine_line(current, current, doubling=True)
        lines = (line,)
        if bit == "1":
            current, line = curve.affine_line(current, point, doubling=False)
            lines += (line,)
        yield lines


def fixed_miller(point, lines):
    acc = ONE12
    for step in lines:
        acc = HOST.square12(acc)
        for line in step:
            acc = HOST.mul_line(acc, evaluated_line(HOST, point, line))
    return acc


@lru_cache(maxsize=8)
def prepare_key(key):
    g1_host, g2_host = Curve(HOST), Curve(HOST, twist=True)
    for point in (key.alpha, *key.ic):
        if point is not None:
            g1_host.require_host(point)
    for point in (key.beta, key.gamma, key.delta):
        g2_host.require_host(point)
    fixed = fixed_miller(g1_host.negate(key.alpha), affine_lines(key.beta))
    return fixed, tuple(affine_lines(key.delta)), tuple(affine_lines(key.gamma))


def fold_msm(key, sources):
    g1_host = Curve(HOST)
    vk_x = key.ic[0]
    for source, point in zip(sources, key.ic[1:], strict=True):
        if not isinstance(source, Dynamic):
            vk_x = g1_host.add_host(vk_x, g1_host.mul_host(point, source))
    return vk_x


@lru_cache(maxsize=8)
def prepare(key, signals):
    if len(key.ic) != len(signals) + 1 or any(type(x) is not int or not 0 <= x < R for x in signals):
        raise ValueError("public signals do not match the BLS12-381 verification key")
    fixed, delta, gamma = prepare_key(key)
    vk_x = fold_msm(key, signals)
    if vk_x is not None:
        fixed = HOST.mul12(fixed, fixed_miller(Curve(HOST).negate(vk_x), gamma))
    return fixed, delta


def require_affine(tower, curve, projective, point, *, homogeneous=False):
    x, y, z = projective
    ax, ay = point
    x_scale = z if homogeneous else curve.square(z)
    dx = curve.sub(x, curve.mul(ax, x_scale))
    y_scale = z if homogeneous else curve.mul(x_scale, z)
    dy = curve.sub(y, curve.mul(ay, y_scale))
    f = tower.fp
    if curve.twist:
        f.all((f.op("OP_BOOLOR", *(f.nonzero(limb) for limb in z)),
               *(f.equal(limb, 0) for limb in chain(dx, dy))))
    else:
        f.all((f.nonzero(z), f.equal(dx, 0), f.equal(dy, 0)))


def check_g1(tower, point, *, pair_doubles=False, z_batch=1, curve_type=Curve, seed=U, beta=BETA):
    # The selected endomorphism (x, y) -> (beta*x, y) acts as -seed² on G1.
    curve = curve_type(tower)
    x, y = point
    f = tower.fp
    f.all((f.equal(curve.equation(point), 0),))
    current = (*point, 1)
    bits = bin(seed**2)[3:]
    unreduced = False
    z_steps = 0
    for i, bit in enumerate(bits):
        # A pair starts with reduced X and Y. Reduce before every mixed
        # addition and the final test.
        boundary = bit == "1" or i == len(bits) - 1
        normalize = not pair_doubles or unreduced or boundary
        if z_batch == 1:
            current, _, _ = curve.double(current, reduce_coordinates=normalize)
        else:
            # X and Y are independent of Z in a=0 doubling. Accumulate
            # the Y factors, then restore the powers of two and reduce
            # before the point leaves this run of doublings.
            (nx, ny, nz), _, _ = curve.double(current, reduce_coordinates=False, z_scale=1)
            z_steps += 1
            if normalize:
                nx, ny = f.reduce(nx), f.reduce(ny)
            if boundary or z_steps == z_batch:
                nz = f.reduce(f.mul(1 << z_steps, nz))
                z_steps = 0
            current = nx, ny, nz
        unreduced = not normalize
        if bit == "1":
            current, _ = curve.add_mixed(current, point)
    require_affine(tower, curve, current, (f.mul(beta, x), f.sub(0, y)))


def script_miller(tower, a, b, minus_c, delta, z, gamma=None, *, bits=SEED_BITS):
    curve = Curve(tower, twist=True)
    f = tower.fp
    f.all(tuple(f.equal(limb, 0) for limb in curve.equation(b)))
    current = (*b, curve.one)
    acc = z
    for step, (bit, lines) in enumerate(zip(bits, delta, strict=True)):
        acc = tower.square12(acc)
        for index, fixed in enumerate(lines):
            x, y, point_z = current
            if index == 0:
                current, slope, yy = curve.double(current)
                zz = curve.square(point_z)
                # Scale the tangent line by 2Y*Z³ in Fp2.
                intercept = curve.sub(curve.mul(slope, x), curve.scale(yy, 2))
                slope = curve.mul(slope, zz)
                factor = curve.mul(current[2], zz)
            else:
                current, slope = curve.add_mixed(current, b)
                factor = current[2]
                # Scale the chord line by H*Z in Fp2 and use its affine endpoint.
                intercept = curve.sub(curve.mul(slope, b[0]), curve.mul(factor, b[1]))
            line = intercept, tower.scale2(slope, f.sub(0, a[0])), tower.scale2(factor, a[1])
            acc = tower.mul_line(tower.mul_line(acc, line), evaluated_line(tower, minus_c, fixed))
            if gamma is not None:
                point, coefficients, finite = gamma
                gamma_line = evaluated_line(tower, point, coefficients[step][index])
                if coefficients[step][index][0] == (0, 0):
                    gamma_line = tuple(
                        tuple(f.select(finite, limb, identity) for limb, identity in zip(pair, unit, strict=True))
                        for pair, unit in zip(gamma_line, ((1, 0), (0, 0), (0, 0)), strict=True)
                    )
                # With a nonzero intercept, the enforced (0,0) encoding of
                # infinity contributes a nonzero Fp2 factor. It vanishes in
                # the Fp12*/Fp6* residue test.
                acc = tower.mul_line(acc, gamma_line)
        if bit == "1":
            acc = tower.mul12(acc, z)
    # The same loop computed [U]B. The untwisted Frobenius acts as -U on G2.
    bx, by = (tower.conjugate2(value) for value in b)
    psi = tower.mul2(bx, PSI_X), tower.scale2(tower.mul2(by, PSI_Y), -1)
    require_affine(tower, curve, current, psi)
    return acc


def unpack_packet(elements=PACKET_BYTES // FIELD_BYTES, *, modulus=Q):
    decode = push(b"\x00") + asm("OP_CAT OP_BIN2NUM OP_DUP OP_0")
    take = (number(FIELD_BYTES) + asm("OP_SPLIT OP_SWAP") + decode
            + asm("OP_FROMALTSTACK OP_DUP OP_TOALTSTACK OP_WITHIN OP_VERIFY OP_SWAP"))
    count = elements - 1
    return (asm("OP_SIZE") + number(elements * FIELD_BYTES) + asm("OP_NUMEQUALVERIFY")
            + number(modulus) + asm("OP_TOALTSTACK") + take * count + decode
            + asm("OP_FROMALTSTACK OP_WITHIN OP_VERIFY"))


def unpack_public(slots):
    return unpack_unsigned_slots(tuple((source.width, source.limit) for _, source in slots))


def unpack_unsigned_slots(slots):
    code = asm("OP_SIZE") + number(sum(width for width, _ in slots)) + asm("OP_NUMEQUALVERIFY")
    for offset, (width, limit) in enumerate(slots):
        if offset < len(slots) - 1:
            code += number(width) + asm("OP_SPLIT OP_SWAP")
        code += push(b"\x00") + asm("OP_CAT OP_BIN2NUM OP_DUP") + number(limit)
        code += asm("OP_LESSTHAN OP_VERIFY")
        if offset < len(slots) - 1:
            code += asm("OP_SWAP")
    return code


def choose_point(f, condition, yes, no):
    return tuple(f.select(condition, a, b) for a, b in zip(yes, no, strict=True))


def add_complete(curve, point, affine):
    f = curve.tower.fp
    x, y, z = point
    ax, ay = affine
    zz = f.mul(z, z)
    h = f.sub(f.mul(ax, zz), x)
    dy = f.sub(f.mul(ay, f.mul(zz, z)), y)
    (mx, my, mz), _ = curve.add_mixed(point, affine)
    mixed = mx, my, f.reduce(mz)
    doubled, _, _ = curve.double(point)
    same_x = choose_point(f, f.nonzero(dy), INFINITY, doubled)
    finite = choose_point(f, f.nonzero(h), mixed, same_x)
    return choose_point(f, f.nonzero(z), finite, (*affine, 1))


def msm_claim(tower, key, sources, values, claim):
    terms = ((scalar, key.ic[index + 1], source.bits)
             for (index, source), scalar in zip(dynamic_slots(sources), values, strict=True))
    return require_fixed_msm_claim(Curve(tower), Curve(HOST), fold_msm(key, sources), terms, claim)


def require_fixed_msm_claim(curve, host, fixed, terms, claim):
    """Check an affine fixed-base MSM claim with unsigned, range-checked scalars."""
    f = curve.tower.fp
    acc = INFINITY if fixed is None else (*fixed, 1)
    for scalar, base, bits in terms:
        if base is None:
            continue
        for offset in range(0, bits, 2):
            remaining = bits - offset
            quotient = f.op("OP_DIV", scalar, 4) if remaining > 2 else 0
            digit = f.sub(scalar, f.mul(quotient, 4))
            point = base
            if remaining > 1:
                twice = host.add_host(base, base)
                thrice = host.add_host(twice, base)
                upper = f.half_digit(digit)
                odd = f.sub(digit, f.mul(upper, 2))
                point = choose_point(f, upper, choose_point(f, odd, thrice, twice), base)
            added = add_complete(curve, acc, point)
            acc = choose_point(f, f.nonzero(digit), added, acc)
            scalar = quotient
            if remaining > 2:
                base = host.add_host(twice, twice)

    x, y, z = acc
    finite = f.nonzero(z)
    zz = f.mul(z, z)
    gx, gy = claim
    dx = f.sub(x, f.mul(gx, zz))
    dy = f.sub(y, f.mul(gy, f.mul(zz, z)))
    f.all((f.equal(f.select(finite, dx, gx), 0), f.equal(f.select(finite, dy, gy), 0)))
    return finite


def proof_stack(inputs):
    a0, a1, b0, b1, b2, b3, c0, c1, *limbs = inputs
    a, b, c = (a0, a1), ((b0, b1), (b2, b3)), (c0, c1)
    z = tuple(tuple(zip(limbs[i:i + 6:2], limbs[i + 1:i + 6:2], strict=True)) for i in (0, 6))
    preimages = tuple(zip(limbs[12::2], limbs[13::2], strict=True))
    return a, b, c, z, *preimages


class VerifierStages:
    """Build the typed stages of one BLS12-381 Script predicate."""

    def __init__(self, key, sources, *, chronicle=False, optimize=False, extra_inputs=None, fp2_rules=FP2_RULES,
                 fp2_selection="uniform", pair_g1_doubles=False, g1_z_batch=1, compact_booleans=False,
                 proof_elements=PACKET_BYTES // FIELD_BYTES):
        self.pair_g1_doubles = pair_g1_doubles
        self.g1_z_batch = g1_z_batch
        self.key, self.sources = key, sources
        self.slots = dynamic_slots(sources)
        self.optimize = optimize
        self.proof_elements = proof_elements
        if extra_inputs is None:
            extra_inputs = 2 if self.slots else 0  # Projective VK_x claim.
        self.field = ScriptField(self.proof_elements + len(self.slots) + extra_inputs,
                                 chronicle=chronicle, assert_checks=optimize, fp2_rules=fp2_rules,
                                 fp2_selection=fp2_selection, compact_booleans=compact_booleans)
        self.tower = Tower(self.field, sparse=optimize, defer_reductions=optimize,
                           mul2_kernel=self.field.multiply2 if optimize else None)
        self.setup = b""

    def read_witness(self):
        if self.slots:
            self.setup = (asm("OP_TOALTSTACK") + unpack_packet(self.proof_elements + 2)
                          + asm("OP_FROMALTSTACK") + unpack_public(self.slots))
        else:
            self.setup = unpack_packet(self.proof_elements)
        inputs = self.field.graph.inputs
        return proof_stack(inputs[:self.proof_elements]), inputs[self.proof_elements:]

    def check_public_inputs(self, public):
        if not self.slots:
            fixed, delta = prepare(self.key, self.sources)
            return fixed, delta, None
        fixed, delta, gamma_lines = prepare_key(self.key)
        gx, gy, *values = public
        finite = msm_claim(self.tower, self.key, self.sources, values, (gx, gy))
        return fixed, delta, ((gx, self.field.sub(0, gy)), gamma_lines, finite)

    def check_g1_points(self, proof, first="a"):
        if first == "c":
            return self.check_g1_a(self.check_g1_c(proof))
        return self.check_g1_c(self.check_g1_a(proof))

    def check_g1_a(self, proof):
        check_g1(self.tower, proof[0], pair_doubles=self.pair_g1_doubles, z_batch=self.g1_z_batch)
        return proof

    def check_g1_c(self, proof):
        check_g1(self.tower, proof[2], pair_doubles=self.pair_g1_doubles, z_batch=self.g1_z_batch)
        return proof

    @staticmethod
    def begin_miller_plan(pairing_key, proof):
        return pairing_key, proof, ""

    @staticmethod
    def append_miller_bit(plan, bit):
        pairing_key, proof, bits = plan
        bits += bit
        if not SEED_BITS.startswith(bits):
            raise ValueError("Miller round plan must match the BLS12-381 seed")
        return pairing_key, proof, bits

    def execute_miller_plan(self, plan):
        pairing_key, proof, bits = plan
        if bits != SEED_BITS:
            raise ValueError("Miller round plan must match the BLS12-381 seed")
        return self.miller_loop(pairing_key, proof, bits=bits)

    def miller_loop(self, pairing_key, proof, *, bits=SEED_BITS):
        a, b, c, z = proof
        fixed, delta, gamma = pairing_key
        tower = self.tower
        result = script_miller(tower, a, b, Curve(tower).negate(c), delta, z, gamma, bits=bits)
        return result, fixed, z

    @staticmethod
    def miller_factors(state):
        return state

    def frobenius_residue(self, z):
        return self.tower.frobenius12(z)

    def residue_product(self, accumulator, fixed, frobenius, *, association="left"):
        # These factors are Fp12 elements. The terminal tests observe the
        # product modulo Q, so field multiplication can commute and associate.
        mul = self.tower.mul12
        if association == "right":
            return mul(accumulator, mul(fixed, frobenius))
        if association == "accumulator-frobenius-first":
            return mul(mul(accumulator, frobenius), fixed)
        return mul(mul(accumulator, fixed), frobenius)

    def check_residue(self, state):
        accumulator, fixed, z = state
        mul = self.tower.mul12
        residue = mul(mul(accumulator, fixed), self.frobenius_residue(z))
        self.require_nonzero_fp6(self.require_fp6(residue))

    def require_fp6(self, residue):
        real, imaginary = residue
        self.field.all(tuple(self.field.equal(limb, 0) for limb in chain.from_iterable(imaginary)))
        return real

    def require_nonzero_fp6(self, real):
        field = self.field
        nonzero = 0
        for limb in chain.from_iterable(real):
            nonzero = field.op("OP_BOOLOR", nonzero, field.nonzero(limb))
        field.all((nonzero,))

    def compile(self, *, compact):
        return self.setup + self.field.compile(compact=compact and (self.optimize or bool(self.slots)))


@lru_cache(maxsize=8)
def verification_script(key, sources, *, compact=True):
    stages = VerifierStages(key, sources)
    proof, public = stages.read_witness()
    pairing_key = stages.check_public_inputs(public)
    proof = stages.check_g1_points(proof)
    stages.check_residue(stages.miller_loop(pairing_key, proof))
    return stages.compile(compact=compact)


def proof_packet(key, signals, proof, *, cofactor_preimages=False):
    fixed, delta = prepare(key, signals)
    g1_host, g2_host = Curve(HOST), Curve(HOST, twist=True)
    g1_host.require_host(proof.a)
    g1_host.require_host(proof.c)
    g2_host.require_host(proof.b)
    minus_c = g1_host.negate(proof.c)
    acc = ONE12
    for b_step, d_step in zip(affine_lines(proof.b), delta, strict=True):
        acc = HOST.square12(acc)
        for line_b, line_delta in zip(b_step, d_step, strict=True):
            acc = HOST.mul_line(acc, evaluated_line(HOST, proof.a, line_b))
            acc = HOST.mul_line(acc, evaluated_line(HOST, minus_c, line_delta))
    product = HOST.mul12(acc, fixed)
    z = HOST.power12(product, RESIDUE_EXPONENT)
    check = HOST.mul12(product, HOST.mul12(HOST.power12(z, U), HOST.frobenius12(z)))
    if any(chain.from_iterable(check[1])) or not any(chain.from_iterable(check[0])):
        raise ValueError("Groth16 proof does not match the BLS12-381 statement")
    limbs = (*proof.a, *proof.b[0], *proof.b[1], *proof.c, *chain.from_iterable(chain.from_iterable(z)))
    if cofactor_preimages:
        inverse = pow(G1_EFFECTIVE_COFACTOR, -1, R)
        limbs += (*g1_host.mul_host(proof.a, inverse), *g1_host.mul_host(proof.c, inverse))
    return b"".join(limb.to_bytes(FIELD_BYTES, "little") for limb in limbs)


class ScriptVerifier:
    def __init__(self, verification_key):
        if isinstance(verification_key, str):
            verification_key = verification_key.encode()
        self.key = read_key(verification_key)
        self.key_digest = sha256(verification_key).hexdigest()

    def sources(self, signals):
        if signals is None:
            return (Dynamic(),) * (len(self.key.ic) - 1)
        if isinstance(signals, (str, bytes)):
            raise ValueError("expected an ordered sequence of public input sources")
        signals = tuple(signals)
        if len(signals) + 1 != len(self.key.ic):
            raise ValueError("public sources do not match the verification key")
        return tuple(source if isinstance(source, Dynamic) else Dynamic() if source is None else element(source, R)
                     for source in signals)

    def compile(self, signals=None, owner=None, *, compact=True):
        """Build the proof predicate, with optional BIP143 ALL owner authorization."""
        if owner is not None and not is_compressed_public_key(owner):
            raise ValueError("owner must be a valid compressed secp256k1 public key")
        script = self.lower(self.sources(signals), compact=compact)
        return script if owner is None else authorize(owner) + script

    def lower(self, sources, *, compact):
        return verification_script(self.key, sources, compact=compact)

    def witness(self, signals, proof, *, sources=_FIXED_WITNESS):
        return self._projective_witness(signals, proof, sources)

    def _projective_witness(self, signals, proof, sources, *, cofactor_preimages=False):
        signals = tuple(signals)
        config = self.sources(signals if sources is _FIXED_WITNESS else sources)
        public = public_packet(config, signals)
        packet = proof_packet(self.key, signals, read_proof(proof), cofactor_preimages=cofactor_preimages)
        if public:
            vk_x = fold_msm(self.key, signals) or (0, 0)
            packet += b"".join(coord.to_bytes(FIELD_BYTES, "little") for coord in vk_x)
            return push(packet) + push(public)
        return push(packet)

    def artifact(self, signals, owner, script, *, compact=True):
        sources = self.sources(signals)
        slots = dynamic_slots(sources)
        artifact = {
            "project": PROJECT_NAME, "schema_version": 1, "proof_system": "groth16", "curve": "bls12-381",
            "minimum_era": "genesis", "transaction_versions": [1, 2],
            "verification_key_sha256": self.key_digest,
            "script_hex": script.hex(), "script_bytes": len(script), "script_sha256": sha256(script).hexdigest(),
            "proof_packet_bytes": PACKET_BYTES,
        }
        if slots:
            artifact.update(
                schema_version=2,
                public_input_sources=tuple(
                    source.configuration() if isinstance(source, Dynamic) else str(source) for source in sources
                ),
                public_packet_bytes=sum(source.width for _, source in slots),
                proof_packet_bytes=PACKET_BYTES + AFFINE_BYTES,
                vk_claim_bytes=AFFINE_BYTES,
                stack_schedule="compact" if compact else "baseline",
            )
        else:
            artifact["public_signals"] = tuple(map(str, sources))
        if owner is not None:
            artifact.update(owner_public_key=owner.hex(), sighash=f"{FLAG:02x}")
        return {**artifact, "artifact_sha256": artifact_digest(artifact)}


def public_output(value, packet):
    """Example application state with a version byte and a canonical public packet."""
    return Output(value, push(b"\x00" + packet) + asm("OP_DROP OP_1"))


def bind_public_output(verifier_script, sources, value, versions=(1, 2)):
    """Authenticate a sole successor output built from the verifier's same public packet.

    Stack on entry: proof packet, public packet, 158-byte BIP143 ALL preimage.
    The verifier is the signature-free proof predicate from ScriptVerifier.compile.
    """
    width = sum(source.width for _, source in dynamic_slots(sources))
    if not width:
        raise ValueError("public output binding needs spend-time inputs")
    suffix = asm("OP_DROP OP_1")
    prefix = public_output(value, bytes(width)).serialize()[:-(width + len(suffix))]
    return (begin(versions) + asm("OP_DUP") + push(prefix) + asm("OP_SWAP OP_CAT")
            + push(suffix) + asm("OP_CAT OP_HASH256") + check_field(OUTPUTS_HASH)
            + verifier_script + asm("OP_VERIFY") + finish())


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--verification-key", type=Path, required=True)
    cli.add_argument("--public", type=Path, help="fixed statement or actual signals for the proof witness")
    cli.add_argument("--input-sources", type=Path, help="JSON array of fixed scalars, nulls, widths, or inclusive bounds")
    cli.add_argument("--stack-schedule", choices=("compact", "baseline"), default="compact",
                     help="stack scheduling for dynamic and mixed public inputs")
    cli.add_argument("--owner", help="optional compressed secp256k1 public key in hex")
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--proof", type=Path, help="snarkjs proof.json for the pinned public signals")
    cli.add_argument("--witness-output", type=Path, help="write the push-only witness prefix in hex")
    args = cli.parse_args()
    if bool(args.proof) != bool(args.witness_output):
        cli.error("--proof and --witness-output must be supplied together")
    if args.proof and not args.public:
        cli.error("--proof needs --public with the proof's full public statement")
    if args.witness_output and args.witness_output.resolve() == args.output.resolve():
        cli.error("artifact and witness need separate output paths")
    try:
        verifier = ScriptVerifier(args.verification_key.read_bytes())
        signals = public_signals(args.public.read_bytes()) if args.public else None
        sources = input_sources(args.input_sources.read_bytes()) if args.input_sources else signals
        owner = bytes.fromhex(args.owner) if args.owner is not None else None
        compact = args.stack_schedule == "compact"
        lock = verifier.compile(sources, owner, compact=compact)
        witness = verifier.witness(signals, args.proof.read_bytes(), sources=sources) if args.proof else None
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(verifier.artifact(sources, owner, lock, compact=compact), indent=2) + "\n")
        if witness is not None:
            args.witness_output.parent.mkdir(parents=True, exist_ok=True)
            args.witness_output.write_text(witness.hex() + "\n")
    except (OSError, ValueError, KeyError, TypeError) as error:
        cli.error(str(error))


if __name__ == "__main__":
    main()
