"""Script kernels for NTT arithmetic over the FIPS 204 ML-DSA ring.

These kernels accept public arithmetic data. They are not payment locks.
"""

from functools import cache
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from fourthgraph.bsv.script import asm, number, push, tile_top
from fourthgraph.wallet.ml_dsa.fips204 import ML_DSA_44, parameters_for_key, scaled_verification_key_rows, verification_key_rows
from fourthgraph.wallet.ml_dsa.polynomial import DEGREE, MODULUS, twiddle

COEFFICIENT_BYTES = 3
POLYNOMIAL_BYTES = DEGREE * COEFFICIENT_BYTES

_Q = number(MODULUS)
_COEFF = number(COEFFICIENT_BYTES)
_REDUCE = _Q + asm("OP_MOD")
_NORMALIZE = asm("OP_DUP OP_0 OP_LESSTHAN OP_IF") + _Q + asm("OP_ADD OP_ENDIF")
_ROLL_TOP = (b"", asm("OP_SWAP"), asm("OP_ROT"))
_SPLIT_COEFFICIENT = _COEFF + asm("OP_SPLIT OP_SWAP")
_INVERSE_SCALE = pow(DEGREE, -1, MODULUS)
_LANE_BYTES = 26
_LANE_RADIX = 1 << (8 * _LANE_BYTES)
# Each centered butterfly grows a lane by at most q. Starting below q,
# all eight stages stay below q**9, which fits on either side of this offset.
# The offset is a multiple of q, so decoding biased lanes preserves residues.
_LANE_OFFSET = (_LANE_RADIX // 2 // MODULUS) * MODULUS
_SPLIT_LANE = number(_LANE_BYTES) + asm("OP_SPLIT OP_SWAP")
_READ_LANE = _SPLIT_LANE + push(b"\x00") + asm("OP_CAT OP_BIN2NUM")
_READ_POSITIVE_LANE = _SPLIT_LANE + asm("OP_BIN2NUM")


def _take(order, index, *, above=0, compact=False):
    position = order.index(index)
    depth = len(order) - position - 1 + above
    order.pop(position)
    if compact and depth < len(_ROLL_TOP):
        return _ROLL_TOP[depth]
    return number(depth) + asm("OP_ROLL")


def _unpack(*, trusted=False):
    """Replace a 768-byte item with canonical coefficients, a[255] on top."""
    if trusted:
        return (_SPLIT_COEFFICIENT + asm("OP_BIN2NUM OP_SWAP")) * DEGREE + asm("OP_DROP")
    code = bytearray(asm("OP_SIZE") + number(POLYNOMIAL_BYTES) + asm("OP_NUMEQUALVERIFY"))
    coefficient = asm("OP_DUP OP_BIN2NUM OP_DUP") + _COEFF + asm("OP_NUM2BIN OP_ROT OP_EQUALVERIFY")
    coefficient += asm("OP_DUP OP_0") + _Q + asm("OP_WITHIN OP_VERIFY")
    for _ in range(DEGREE):
        code += _COEFF + asm("OP_SPLIT OP_SWAP") + coefficient + asm("OP_SWAP")
    return bytes(code) + asm("OP_DROP")


def _forward_butterfly(twiddle):
    # [a, b] -> [(a-z*b) mod q, (a+z*b) mod q].
    code = number(twiddle) + asm("OP_MUL") + _REDUCE
    code += asm("OP_2DUP OP_ADD") + _REDUCE + asm("OP_TOALTSTACK")
    code += asm("OP_SUB") + _Q + asm("OP_ADD") + _REDUCE
    return code + asm("OP_FROMALTSTACK")


def _inverse_butterfly(twiddle):
    # [a, b] -> [(-z*(a-b)) mod q, (a+b) mod q], with twiddle = -z mod q.
    code = asm("OP_2DUP OP_ADD") + _REDUCE + asm("OP_TOALTSTACK")
    code += asm("OP_SUB") + _Q + asm("OP_ADD")
    code += number(twiddle) + asm("OP_MUL") + _REDUCE
    return code + asm("OP_FROMALTSTACK")


def _signed_forward_butterfly(twiddle):
    # Signed residues keep |coefficient| < q without normalizing after every
    # butterfly. The unreduced product and sum fit below q² (< 2^46).
    code = number(twiddle) + asm("OP_MUL")
    code += asm("OP_2DUP OP_ADD") + _REDUCE + asm("OP_TOALTSTACK")
    return code + asm("OP_SUB") + _REDUCE + asm("OP_FROMALTSTACK")


def _signed_inverse_butterfly(twiddle):
    code = asm("OP_2DUP OP_ADD") + _REDUCE + asm("OP_TOALTSTACK")
    code += asm("OP_SUB") + number(twiddle) + asm("OP_MUL") + _REDUCE
    return code + asm("OP_FROMALTSTACK")


def _centered_twiddle(zeta):
    return zeta - MODULUS if zeta > MODULUS // 2 else zeta


def _compact_butterfly(operand, *, inverse, sum_first=False):
    # Reduce at serialization. All eight stages grow magnitudes by at most
    # 2q each, so even after inverse scaling they fit in 30 ScriptNum bytes.
    multiply = operand + asm("OP_MUL")
    butterfly = asm("OP_2DUP OP_SUB OP_TOALTSTACK OP_ADD" if sum_first
                    else "OP_2DUP OP_ADD OP_TOALTSTACK OP_SUB")
    return (butterfly + multiply if inverse else multiply + butterfly) + asm("OP_FROMALTSTACK")


def transform_script(*, inverse=False, signed_residues=False, compact=False):
    """Replace the top canonical polynomial with its FIPS 204 NTT or INTT."""
    return _transform(inverse=inverse, signed_residues=signed_residues, compact=compact)


@cache
def _transform_stages(*, inverse):
    stages = range(DEGREE.bit_length() - 1)
    index = DEGREE if inverse else 0
    layers = []
    if not inverse:
        stages = reversed(stages)
    for stage in stages:
        width = 1 << stage
        factors = []
        for _ in range(DEGREE // (2 * width)):
            index += -1 if inverse else 1
            zeta = twiddle(index)
            factors.append(MODULUS - zeta if inverse else zeta)
        layers.append((width, tuple(factors)))
    return tuple(layers)


def _butterflies(order, *, inverse, signed_residues=False, compact=False):
    code = bytearray()
    if inverse:
        butterfly = _signed_inverse_butterfly if signed_residues else _inverse_butterfly
    else:
        butterfly = _signed_forward_butterfly if signed_residues else _forward_butterfly
    for width, factors in _transform_stages(inverse=inverse):
        for group, zeta in enumerate(factors):
            start = group * 2 * width
            operations = (_compact_butterfly(number(_centered_twiddle(zeta)), inverse=inverse)
                          if compact else butterfly(zeta))
            for left in range(start, start + width):
                right = left + width
                code += _take(order, left, compact=compact)
                code += _take(order, right, above=1, compact=compact) + operations
                order.extend((right, left))
    return code


def _paired_twiddles(first_pair, second_pair, *, inverse, reuse):
    """Emit setup literals and the four twiddle reads in execution order."""
    operands = tuple(number(_centered_twiddle(zeta)) for zeta in (*reversed(first_pair), *second_pair))
    first_right, first_left, second_left, second_right = operands
    if reuse:
        # The two saved twiddles sit below four live coefficients. In the
        # inverse kernels a difference has already consumed two of them.
        depth = 3 if inverse else 4
        near = number(depth) + asm("OP_PICK")
        far = number(depth + 1) + asm("OP_PICK")
        if inverse:
            return second_left + first_right, (near, first_left, far, far + asm("OP_NEGATE"))
        return first_right + second_left, (far, far, near, second_right)
    if not inverse and len(first_right) > 3:
        # With one block in the group, cache its shared first-stage factor until
        # the next butterfly. Both butterflies still balance the altstack.
        operands = (first_right + asm("OP_DUP OP_TOALTSTACK"), asm("OP_FROMALTSTACK"),
                    second_left, second_right)
    return b"", operands


def _paired_butterflies(order, *, inverse, sorted_output=False):
    """Evaluate two dependent layers while each four-coefficient group is on top."""
    code = bytearray()
    layers = _transform_stages(inverse=inverse)
    for (first_width, first), (second_width, second) in zip(layers[::2], layers[1::2], strict=True):
        width = min(first_width, second_width)
        groups = tuple(enumerate(range(0, DEGREE, 4 * width)))
        sort_tail = sorted_output and not inverse and width == 1
        for group, start in (reversed(groups) if sort_tail else groups):
            if inverse:
                first_pair = first[2 * group:2 * group + 2]
                # The final inputs are reversed. Their sum stays the same,
                # and the negated twiddle compensates for the opposite difference.
                second_pair = (second[group], MODULUS - second[group])
            else:
                first_pair, second_pair = (first[group],) * 2, second[2 * group:2 * group + 2]
                if sort_tail:
                    second_pair = second_pair[::-1]
            setup, operands = _paired_twiddles(first_pair, second_pair, inverse=inverse, reuse=width > 1)
            first_right, first_left = (_compact_butterfly(operand, inverse=inverse, sum_first=sort_tail)
                                       for operand in operands[:2])
            second_left, second_right = (_compact_butterfly(operand, inverse=inverse) for operand in operands[2:])
            # The final forward layer processes groups in descending order and
            # yields [d, b, c, a], so pointwise consumes labels 0 through 255.
            block = first_right + asm("OP_2SWAP") + first_left
            block += asm("OP_ROT") + second_left
            block += asm("OP_2SWAP" if inverse else "OP_2SWAP OP_SWAP") + second_right
            if setup:
                block += asm("OP_2ROT")
            code += setup
            for a in range(start, start + width):
                b, c, d = a + first_width, a + second_width, a + 3 * width
                for above, index in enumerate((a, b, c, d), start=2 if setup else 0):
                    code += _take(order, index, above=above, compact=True)
                code += block
                order.extend((d, b, c, a) if sort_tail else (c, a, d, b))
            if setup:
                code += asm("OP_2DROP")
    return code


@cache
def _positive_lane_offset():
    # Propagate absolute bounds through the same centered butterflies as the
    # emitted code. Adding the offset changes none of the residues mod q.
    maximum = 0
    for inverse in (False, True):
        bounds = [MODULUS - 1] * DEGREE
        for width, factors in _transform_stages(inverse=inverse):
            for group, zeta in enumerate(factors):
                start = group * 2 * width
                factor = abs(_centered_twiddle(zeta))
                for left in range(start, start + width):
                    right = left + width
                    a, b = bounds[left], bounds[right]
                    if inverse:
                        bounds[left], bounds[right] = a + b, (a + b) * factor
                    else:
                        bounds[left] = bounds[right] = a + b * factor
        maximum = max(maximum, max(bounds))
    offset = (maximum // MODULUS + 1) * MODULUS
    # The top bit of every lane stays clear, including the high lane of the
    # whole packed integer, so the serialized values need no sign byte.
    assert maximum + offset < _LANE_RADIX // 2
    return offset


@cache
def _transform(*, inverse, signed_residues=False, compact=False, trusted=False):
    code = bytearray(_unpack(trusted=trusted))
    order = list(range(DEGREE))
    code += _butterflies(order, inverse=inverse, signed_residues=signed_residues, compact=compact)

    scale = number(_INVERSE_SCALE) + asm("OP_MUL") + _REDUCE if inverse else b""
    if compact:
        code += asm("OP_0")
        for index in range(DEGREE):
            code += _take(order, index, above=1, compact=True)
            code += (scale if inverse else _REDUCE) + _NORMALIZE + _COEFF + asm("OP_NUM2BIN OP_CAT")
        return bytes(code)

    # Reserve the result on the altstack while the last coefficients are rolled.
    normalize = _NORMALIZE if signed_residues else b""
    code += asm("OP_0 OP_TOALTSTACK")
    for index in range(DEGREE):
        code += _take(order, index) + scale + normalize + _COEFF + asm("OP_NUM2BIN")
        code += asm("OP_FROMALTSTACK OP_SWAP OP_CAT OP_TOALTSTACK")
    return bytes(code) + asm("OP_FROMALTSTACK")


@cache
def ring_product_script():
    """Replace two canonical polynomials with their product in Z_q[X]/(X^256+1)."""
    forward = transform_script()
    code = bytearray(forward + asm("OP_SWAP") + forward)
    split = _COEFF + asm("OP_SPLIT OP_SWAP OP_BIN2NUM")
    product = split + asm("OP_TOALTSTACK OP_SWAP") + split
    product += asm("OP_FROMALTSTACK OP_MUL") + _REDUCE + _COEFF + asm("OP_NUM2BIN")
    code += (product + asm("OP_TOALTSTACK OP_SWAP")) * DEGREE
    code += asm("OP_2DROP OP_0")
    code += asm("OP_FROMALTSTACK OP_SWAP OP_CAT") * DEGREE
    return bytes(code) + transform_script(inverse=True)


def verification_equation_script(public_key, *, signed_residues=False, compact=False):
    """Evaluate the fixed-key verification equation on already-decoded polynomials.

    Input is one packed item containing c and the response polynomials in
    canonical coefficient form. The output contains the reconstructed rows
    for the key's parameter set. Signature decoding, the challenge, the z
    norm, and hint use remain caller checks.
    """
    rows = list(verification_key_rows(public_key))
    if compact:
        return _compact_equation(rows)
    input_count = len(rows[0])
    code = bytearray(asm("OP_SIZE") + number(input_count * POLYNOMIAL_BYTES) + asm("OP_NUMEQUALVERIFY"))
    split_polynomial = number(POLYNOMIAL_BYTES) + asm("OP_SPLIT OP_SWAP")
    code += (split_polynomial + transform_script(signed_residues=signed_residues) + asm("OP_TOALTSTACK")) * input_count
    code += asm("OP_DROP OP_0") + asm("OP_FROMALTSTACK OP_SWAP OP_CAT") * input_count

    for row in rows:
        code += asm("OP_0")
        for coefficient in range(DEGREE):
            code += asm("OP_0")  # Sum of the five NTT-domain products.
            for column, fixed in enumerate(row):
                offset = column * POLYNOMIAL_BYTES + coefficient * COEFFICIENT_BYTES
                code += asm("OP_2 OP_PICK") + number(offset) + asm("OP_SPLIT OP_NIP")
                code += _COEFF + asm("OP_SPLIT OP_DROP OP_BIN2NUM")
                code += number(fixed[coefficient]) + asm("OP_MUL OP_ADD")
            code += _REDUCE + _COEFF + asm("OP_NUM2BIN OP_CAT")
        code += transform_script(inverse=True, signed_residues=signed_residues) + asm("OP_TOALTSTACK")

    code += asm("OP_DROP OP_0") + asm("OP_FROMALTSTACK OP_SWAP OP_CAT") * len(rows)
    return bytes(code)


def checked_equation_script(public_key, *, paired=True, signed_challenge=False):
    """Reconstruct rows from the sampler and the range-checked signed response."""
    return _packed_equation(scaled_verification_key_rows(public_key), paired=paired, signed_challenge=signed_challenge)


def packed_response_equation_script(public_key, *, compact_packing=False, encode_pointwise=number):
    """Reconstruct rows from one-byte c and an already range-checked wire z."""
    return _packed_equation(scaled_verification_key_rows(public_key), paired=True, signed_challenge=True,
                            packed_response=True, compact_packing=compact_packing,
                            parameters=parameters_for_key(public_key), encode_pointwise=encode_pointwise)


def _compact_equation(rows):
    input_count, row_count = len(rows[0]), len(rows)
    code = bytearray(asm("OP_SIZE") + number(input_count * POLYNOMIAL_BYTES) + asm("OP_NUMEQUALVERIFY"))
    split_polynomial = number(POLYNOMIAL_BYTES) + asm("OP_SPLIT OP_SWAP")
    forward = _transform(inverse=False, compact=True)
    code += (split_polynomial + forward + asm("OP_TOALTSTACK")) * input_count
    code += asm("OP_DROP") + asm("OP_FROMALTSTACK") * input_count + asm("OP_0") * row_count

    # The stack holds the polynomial tails followed by the row buffers.
    # Read each column's next coefficient once for all rows.
    read = number(input_count + row_count - 1) + asm("OP_ROLL")
    read += _SPLIT_COEFFICIENT + asm("OP_BIN2NUM OP_TOALTSTACK")
    read = read * input_count + asm("OP_FROMALTSTACK") * input_count
    pack_coefficient = _REDUCE + _COEFF + asm("OP_NUM2BIN")
    for coefficient in range(DEGREE):
        code += read
        for row_index, row in enumerate(reversed(rows)):
            last_row = row_index == row_count - 1
            code += _dot_product(reversed(row), coefficient, consume=last_row)
            code += pack_coefficient
            depth = (input_count if last_row else 2 * input_count) + 1
            code += number(depth) + asm("OP_ROLL OP_SWAP OP_CAT OP_TOALTSTACK")
        code += asm("OP_FROMALTSTACK") * row_count
    drop_tails = asm("OP_2DROP") * (input_count // 2) + asm("OP_DROP") * (input_count % 2)
    inverse = _transform(inverse=True, compact=True, trusted=True)
    code += (inverse + asm("OP_TOALTSTACK")) * row_count + drop_tails
    return bytes(code) + asm("OP_FROMALTSTACK") + asm("OP_FROMALTSTACK OP_CAT") * (row_count - 1)


def _dot_product(columns, coefficient, *, consume, encode_constant=number):
    """Apply fixed coefficients to NTT values ordered from the top down."""
    # Every FIPS 204 profile supplies at least three values. Duplicating the
    # first three as a group lets us consume them with SWAP while preserving
    # the original input for subsequent rows.
    code = bytearray(b"" if consume else asm("OP_3DUP"))
    for column, values in enumerate(columns):
        if column:
            code += asm("OP_SWAP") if consume or column < 3 else number(column + 1) + asm("OP_PICK")
        code += encode_constant(values[coefficient]) + asm("OP_MUL")
        if column:
            code += asm("OP_ADD")
    return code


def _packed_bias(lanes, offset):
    return number(offset * sum(_LANE_RADIX ** index for index in range(lanes)))


def _packed_equation(rows, *, paired, signed_challenge, packed_response=False, compact_packing=False,
                     parameters=ML_DSA_44, encode_pointwise=number):
    input_count, row_count = len(rows[0]), len(rows)
    offset = _positive_lane_offset() if paired else _LANE_OFFSET
    read_lane = _READ_POSITIVE_LANE if paired else _READ_LANE
    extra_byte = 0 if paired else 1
    challenge_bytes = DEGREE if signed_challenge else POLYNOMIAL_BYTES
    response_bytes = DEGREE * parameters.response_bits // 8 if packed_response else POLYNOMIAL_BYTES
    code = bytearray(asm("OP_SIZE") + number(challenge_bytes + (input_count - 1) * response_bytes)
                     + asm("OP_NUMEQUALVERIFY"))
    code += asm("OP_TOALTSTACK") + number(_LANE_RADIX) + _packed_bias(input_count, offset)
    code += asm("OP_FROMALTSTACK")
    if packed_response:
        code += _pack_wire_response(input_count, response_bytes, parameters, compact_packing=compact_packing)
    else:
        code += _pack_signed_response(input_count, challenge_bytes, signed_challenge=signed_challenge)
    restore = asm("OP_FROMALTSTACK") * DEGREE
    if compact_packing:
        # The radix is no longer needed. Add the packed bias to coefficient
        # zero, so the constant term contributes it to every forward output.
        code += asm("OP_NIP") + restore + number(DEGREE) + asm("OP_ROLL OP_ADD")
    else:
        code += restore

    order = list(reversed(range(DEGREE)))
    code += (_paired_butterflies(order, inverse=False, sorted_output=compact_packing) if paired
             else _butterflies(order, inverse=False, compact=True))
    if compact_packing:
        assert order == list(reversed(range(DEGREE)))
        code += _Q
    for coefficient in range(DEGREE):
        if compact_packing:
            code += asm("OP_SWAP")
        else:
            code += _take(order, coefficient, compact=True)
            code += number(len(order) + 1) + asm("OP_PICK OP_ADD")
        code += number(_LANE_BYTES * input_count + extra_byte) + asm("OP_NUM2BIN")
        if packed_response:
            code += _pack_pointwise_rows(rows, coefficient, input_count, shared_modulus=compact_packing,
                                         encode_constant=encode_pointwise)
        else:
            # The biased values are congruent to the forward NTT values mod q.
            code += (read_lane + asm("OP_SWAP")) * input_count + asm("OP_DROP")
            for row_index, row in enumerate(rows):
                code += _dot_product(row, coefficient, consume=row_index == row_count - 1)
                code += _REDUCE + asm("OP_TOALTSTACK")
            multiply = number(len(order) + 2) + asm("OP_PICK OP_MUL")
            code += asm("OP_FROMALTSTACK")
            code += (multiply + asm("OP_FROMALTSTACK OP_ADD")) * (row_count - 1)
            code += asm("OP_TOALTSTACK")

    # All forward coefficients have been consumed. The altstack holds one
    # packed coefficient per inverse butterfly input, with row zero low.
    code += asm("OP_DROP") if compact_packing else asm("OP_2DROP")
    code += _packed_bias(row_count, offset) + restore
    order = list(reversed(range(DEGREE)))
    code += (_paired_butterflies(order, inverse=True) if paired
             else _butterflies(order, inverse=True, compact=True))
    if packed_response:
        return bytes(code) + _serialize_positive_rows(order, row_count, fixed_bias=compact_packing)
    return bytes(code) + _serialize_inverse_rows(order, row_count, positive=paired)


def _pack_signed_response(input_count, challenge_bytes, *, signed_challenge):
    code = number(challenge_bytes) + asm("OP_SPLIT")
    code += (number(POLYNOMIAL_BYTES) + asm("OP_SPLIT")) * (input_count - 2)
    # The packed challenge and signed responses were checked upstream. Read
    # each coefficient across the five polynomial tails in Horner order.
    read = _SPLIT_COEFFICIENT + asm("OP_BIN2NUM")
    challenge_read = asm("OP_1 OP_SPLIT OP_SWAP OP_BIN2NUM") if signed_challenge else read
    first = number(input_count - 1) + asm("OP_ROLL") + challenge_read
    next_lane = number(input_count + 2) + asm("OP_PICK OP_MUL")
    next_lane += number(input_count) + asm("OP_ROLL") + read + asm("OP_ROT OP_ADD")
    code += (first + next_lane * (input_count - 1) + asm("OP_TOALTSTACK")) * DEGREE
    return code + asm("OP_2DROP") * (input_count // 2) + asm("OP_DROP") * (input_count % 2)


def _pack_wire_response(input_count, response_bytes, parameters, *, compact_packing=False):
    if compact_packing:
        return _pack_expanded_wire_response(input_count, parameters)

    unsigned = push(b"\x00") + asm("OP_CAT OP_BIN2NUM")
    code = (asm("OP_TOALTSTACK") + number(parameters.gamma1) + number(1 << parameters.response_bits)
            + asm("OP_FROMALTSTACK"))
    code += number(DEGREE) + asm("OP_SPLIT")
    split = number(response_bytes) + asm("OP_SPLIT OP_SWAP") + unsigned + asm("OP_SWAP")
    code += split * (input_count - 2) + unsigned

    # The challenge tail and the z tails are on top. Pull one coefficient
    # from each tail while forming the wide NTT input lane.
    challenge = number(input_count - 1) + asm("OP_ROLL OP_1 OP_SPLIT OP_SWAP OP_BIN2NUM")
    roll_tail = number(input_count) + asm("OP_ROLL")
    lane_radix = number(input_count + 5) + asm("OP_PICK")
    wire_radix = number(input_count + 2) + asm("OP_PICK")
    response = roll_tail + asm("OP_DUP") + wire_radix + asm("OP_MOD")
    response += number(input_count + 3) + asm("OP_PICK OP_SWAP OP_SUB")
    response += asm("OP_SWAP") + wire_radix + asm("OP_DIV OP_ROT")
    response += lane_radix + asm("OP_MUL OP_ROT OP_ADD")
    pack = challenge + response * (input_count - 1)
    code += (pack + asm("OP_TOALTSTACK")) * DEGREE
    remaining = input_count + 2  # polynomial tails, response bias and wire radix
    return code + asm("OP_2DROP") * (remaining // 2) + asm("OP_DROP") * (remaining % 2)


def _pack_expanded_wire_response(input_count, parameters):
    # The bitwise complement of u is z + gamma1 - 1. Subtract the bias once
    # from the combined lanes after concatenating the challenge and response.
    bias = _packed_bias(input_count - 1, parameters.gamma1 - 1)
    code = asm("OP_TOALTSTACK") + bias + asm("OP_FROMALTSTACK")
    code += number(DEGREE) + asm("OP_SPLIT") + _expand_wire_response(parameters)
    code += (number(POLYNOMIAL_BYTES) + asm("OP_SPLIT")) * (input_count - 2)
    challenge = number(input_count - 1) + asm("OP_ROLL OP_1 OP_SPLIT OP_SWAP OP_BIN2NUM")
    response = number(input_count) + asm("OP_ROLL") + _SPLIT_COEFFICIENT + asm("OP_BIN2NUM OP_ROT")
    response += number(input_count + 4) + asm("OP_PICK OP_MUL OP_ADD")
    store = number(input_count + 1) + asm("OP_PICK OP_SUB OP_TOALTSTACK")
    code += (challenge + response * (input_count - 1) + store) * DEGREE
    remaining = input_count + 1  # polynomial tails and the response bias
    return code + asm("OP_2DROP") * (remaining // 2) + asm("OP_DROP") * (remaining % 2)


@cache
def _expand_wire_response(parameters):
    """Complement the wire response and spread each coefficient into three bytes."""
    def zero_bytes(size):
        return asm("OP_0") + number(size) + asm("OP_NUM2BIN")

    def ones_bytes(size):
        return push(b"\xff") + tile_top(size)

    bits = parameters.response_bits
    gap = 8 * COEFFICIENT_BYTES - bits
    wire_width = DEGREE * bits // 8
    columns = parameters.columns
    append_padding = zero_bytes(POLYNOMIAL_BYTES - wire_width) + asm("OP_CAT")
    prepare = number(wire_width) + asm("OP_SPLIT OP_SWAP") + append_padding + asm("OP_TOALTSTACK")
    code = asm("OP_INVERT") + prepare * (columns - 1) + append_padding
    code += asm("OP_FROMALTSTACK OP_SWAP OP_CAT") * (columns - 1)
    fit = number(POLYNOMIAL_BYTES * columns) + asm("OP_NUM2BIN")

    for level in reversed(range(DEGREE.bit_length() - 1)):
        half = 1 << level
        half_bits = bits * half
        block_bytes = 2 * half * COEFFICIENT_BYTES
        mask = push((((1 << half_bits) - 1) << half_bits).to_bytes(block_bytes, "little"))
        if half_bits % 8 == 0:
            width = half_bits // 8
            tiled_mask = (zero_bytes(width) + ones_bytes(width) + asm("OP_CAT")
                          + zero_bytes(block_bytes - 2 * width) + asm("OP_CAT"))
            mask = min(mask, tiled_mask, key=len)
        mask += tile_top(DEGREE * columns // (2 * half))

        # The high half is dense in each padded block. Replace it with the
        # same bits shifted past the low half's gap. Other blocks are disjoint.
        # The highest bit stays in the padding, so each vector stays nonnegative.
        shift = gap * half
        factor = number((1 << shift) - 1)
        if shift % 8 == 0:
            tiled_factor = ones_bytes(shift // 8) + push(b"\x00") + asm("OP_CAT OP_BIN2NUM")
            factor = min(factor, tiled_factor, key=len)
        code += asm("OP_DUP") + mask + asm("OP_AND OP_BIN2NUM")
        code += factor + asm("OP_MUL OP_SWAP OP_BIN2NUM OP_ADD") + fit
    return code


def _pack_pointwise_rows(rows, coefficient, input_count, *, shared_modulus=False, encode_constant=number):
    # Keep q below the forward lanes for all dot products. Serialize
    # the reduced rows to fixed-width lanes and concatenate them for INTT.
    code = b"" if shared_modulus else _Q + asm("OP_SWAP")
    code += (_READ_POSITIVE_LANE + asm("OP_SWAP")) * (input_count - 1) + asm("OP_BIN2NUM")
    for row_index, row in enumerate(reversed(rows)):
        last = row_index == len(rows) - 1
        code += _dot_product(row, coefficient, consume=last, encode_constant=encode_constant)
        if last:
            code += asm("OP_OVER") if shared_modulus else asm("OP_SWAP")
        else:
            code += number(input_count + 1) + asm("OP_PICK")
        code += asm("OP_MOD") + number(_LANE_BYTES) + asm("OP_NUM2BIN OP_TOALTSTACK")
    code += asm("OP_FROMALTSTACK") + asm("OP_FROMALTSTACK OP_CAT") * (len(rows) - 1)
    return code + asm("OP_BIN2NUM OP_TOALTSTACK")


def _serialize_positive_rows(order, lanes, *, fixed_bias=False):
    # q stays just below the row accumulators, at a fixed depth for each lane.
    code = bytearray(number(DEGREE) + asm("OP_ROLL") if fixed_bias else b"")
    code += _Q + asm("OP_0") * lanes
    with_tail = number(lanes + 2) + asm("OP_PICK OP_MOD OP_3 OP_NUM2BIN")
    with_tail += number(lanes + 1) + asm("OP_ROLL OP_SWAP OP_CAT OP_SWAP")
    last = asm("OP_BIN2NUM") + number(lanes + 1) + asm("OP_PICK OP_MOD OP_3 OP_NUM2BIN")
    last += number(lanes) + asm("OP_ROLL OP_SWAP OP_CAT")
    for index in range(DEGREE):
        code += _take(order, index, above=lanes + 1 + int(fixed_bias), compact=True)
        bias_depth = lanes + 2 if fixed_bias else len(order) + lanes + 2
        depth = number(bias_depth) + asm("OP_PICK")
        code += depth + asm("OP_ADD") + number(_LANE_BYTES * lanes) + asm("OP_NUM2BIN")
        code += (_READ_POSITIVE_LANE + with_tail) * (lanes - 1) + last
    return bytes(code) + asm("OP_CAT") * (lanes - 1) + asm("OP_NIP OP_NIP")


def _serialize_inverse_rows(order, lanes, *, positive=False):
    read_lane = _READ_POSITIVE_LANE if positive else _READ_LANE
    code = bytearray(asm("OP_0") * lanes)
    for index in range(DEGREE):
        code += _take(order, index, above=lanes, compact=True)
        depth = number(len(order) + lanes + 1) + asm("OP_PICK")
        width = _LANE_BYTES * lanes + (0 if positive else 1)
        code += depth + asm("OP_ADD") + number(width) + asm("OP_NUM2BIN")
        append = _COEFF + asm("OP_NUM2BIN") + number(lanes + 1) + asm("OP_ROLL OP_SWAP OP_CAT OP_SWAP")
        code += (read_lane + _REDUCE + append) * lanes + asm("OP_DROP")
    return bytes(code) + asm("OP_CAT") * (lanes - 1) + asm("OP_NIP")
