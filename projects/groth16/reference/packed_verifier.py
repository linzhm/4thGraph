"""Experimental fixed two-lane verifier for plain BLS12-381 keys with three finite IC points."""

from functools import cache
from hashlib import sha256

from field import Q, Tower
from packed_field import BASE, PackedField, Word
from projective import Jacobian
from proof_bundle import FIELD_BYTES, FIELD_COUNT
from public_inputs import INFINITY, _add_fixed
from shared.script import asm, number, push
from verifier import BITS, Curve, check_g1_projective, check_g2, prepare_key


KEY_FIELDS = 20


def key_bytes(key):
    if len(key.ic) != 3 or any(p is None for p in key.ic):
        raise ValueError("packed profile requires three finite IC points")
    prepare_key(key, (0, 0))
    fields = (*key.alpha, *(v for point in (key.beta, key.gamma, key.delta) for pair in point for v in pair),
              *(v for point in key.ic for v in point))
    return b"".join(v.to_bytes(FIELD_BYTES, "little") for v in reversed(fields))


def _public_point(field, ic, high, low, claimed):
    scalar = field.program
    jac = Jacobian(Curve(field))
    bits = []
    for limb in (high, low):
        scalar.require(scalar.less_than(limb, 2**128))
        digits = []
        for _ in range(128):
            quotient = scalar.divide(limb, 2)
            digits.append(scalar.sub(limb, scalar.mul(quotient, 2)))
            limb = quotient
        bits.append(digits)
    acc = INFINITY
    for i in reversed(range(128)):
        acc, _ = jac.double(acc)
        for digits, base in zip(bits, ic[1:], strict=True):
            candidate = _add_fixed(jac.curve, jac, acc, base)
            acc = tuple(Word(scalar.select(digits[i], field.word(y).value, field.word(n).value),
                             max(field.word(y).bound, field.word(n).bound))
                        for y, n in zip(candidate, acc, strict=True))
    x, y, z = _add_fixed(jac.curve, jac, acc, ic[0])
    finite = field.nonzero(z)
    z2 = field.mul(z, z)
    for coord, affine, scale in ((x, claimed[0], z2), (y, claimed[1], field.mul(z2, z))):
        field.zero(field.select(finite, field.sub(coord, field.mul(affine, scale)), affine))
    return finite


@cache
def kernel():
    """Compile one key-independent pairing program. Each word holds the two proof lanes."""
    field = PackedField()
    p = field.program
    low, high = field.input(), field.input()

    def coord():
        return Word(field.input(), Q - 1)

    def fp2():
        return coord(), coord()

    def g2point():
        return fp2(), fp2()

    claimed, a, b, c = fp2(), fp2(), g2point(), fp2()
    z = tuple(fp2() for _ in range(6))
    alpha, beta, gamma, delta = fp2(), g2point(), g2point(), g2point()
    ic = tuple(fp2() for _ in range(3))
    finite = _public_point(field, ic, high, low, claimed)
    g1, twist = Curve(field), Curve(field, twist=True)
    check_g1_projective(g1, a)
    check_g1_projective(g1, c)
    twist.check_point(b)
    jac = Jacobian(twist)
    evaluations = (a, g1.negate(c), g1.negate(claimed), g1.negate(alpha))
    bases = (b, delta, gamma, beta)
    running = list(map(jac.lift, bases))
    tower = Tower(field)
    value = z
    # Interleave all four Groth16 Miller terms. Projective line scale factors
    # lie in Fq2 and disappear in the same Fq6 residue test as the scalar verifier.
    for bit in BITS:
        value = tower.mul12(value, value)
        for is_addition in range(1 + int(bit)):
            for index, (base, point) in enumerate(zip(bases, evaluations, strict=True)):
                if is_addition:
                    running[index], line = jac.add_mixed(running[index], base, point)
                else:
                    running[index], line = jac.double(running[index], point)
                if index == 2:
                    line = tuple(tuple(field.select(finite, limb, unit) for limb, unit in zip(pair, default, strict=True))
                                 for pair, default in zip(line, ((1, 0), (0, 0), (0, 0)), strict=True))
                value = tower.mul_line(value, line)
        if bit == "1":
            value = tower.mul12(value, z)
    check_g2(twist, b, running[0], projective=True)
    value = tower.mul12(value, tower.frobenius(z))
    for pair in value[1::2]:
        for limb in pair:
            field.zero(limb)
    nonzero = 0
    for pair in value[::2]:
        for limb in pair:
            nonzero = field.add(nonzero, field.nonzero(limb))
    field.require(nonzero)
    return p.compile(reuse_constants=True, stage_constants_on_use=True)[0]


def verification_script(keys):
    keys = tuple(keys)
    if len(keys) not in (1, 2) or len(set(keys)) != len(keys):
        raise ValueError("expected one or two distinct policy keys")
    code = bytearray(asm("OP_DEPTH") + number(2 * len(keys) + 2) + asm("OP_NUMEQUALVERIFY OP_TOALTSTACK OP_TOALTSTACK"))

    def row(key):
        return (asm("OP_SIZE") + number(FIELD_BYTES * FIELD_COUNT) + asm("OP_NUMEQUALVERIFY OP_OVER OP_SHA256")
                + push(sha256(key_bytes(key)).digest()) + asm("OP_EQUALVERIFY OP_CAT"))

    if len(keys) == 2:
        code.extend(row(keys[1]) + asm("OP_TOALTSTACK") + row(keys[0]) + asm("OP_FROMALTSTACK"))
    else:
        code.extend(row(keys[0]) + asm("OP_DUP"))
    # Unpack rows in lockstep; every coordinate is canonical before the packed arithmetic.
    read = asm("OP_BIN2NUM OP_DUP OP_0") + number(Q) + asm("OP_WITHIN OP_VERIFY")
    pack = (number(FIELD_BYTES) + asm("OP_SPLIT OP_TOALTSTACK OP_SWAP") + number(FIELD_BYTES)
            + asm("OP_SPLIT OP_TOALTSTACK") + read + asm("OP_SWAP") + read
            + number(BASE) + asm("OP_MUL OP_ADD OP_FROMALTSTACK OP_FROMALTSTACK"))
    code.extend(pack * (KEY_FIELDS + FIELD_COUNT))
    code.extend(asm("OP_2DROP OP_FROMALTSTACK OP_FROMALTSTACK"))
    return bytes(code) + kernel()
