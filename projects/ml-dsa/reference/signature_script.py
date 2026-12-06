"""ML-DSA signature decoding and response norm checking in Bitcoin Script.

This fragment implements FIPS 204 sigDecode and the verification norm bound.
It consumes a signature byte vector and exposes public arithmetic inputs for
subsequent verifier stages. It does not authorize a payment.
"""

from functools import cache
from math import gcd
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from fips204 import GAMMA1, ML_DSA_44, RESPONSE_BITS, RESPONSE_NORM_LIMIT
from ntt_script import COEFFICIENT_BYTES
from polynomial import DEGREE, MODULUS
from fourthgraph.bsv.script import asm, number, push, tile_top

CHALLENGE_BYTES = 32
RESPONSE_COUNT = HINT_ROWS = 4
RESPONSE_PACKED_BYTES = RESPONSE_COUNT * DEGREE * RESPONSE_BITS // 8
RESPONSE_RESIDUE_BYTES = RESPONSE_COUNT * DEGREE * COEFFICIENT_BYTES
HINT_WEIGHT_LIMIT = 80
HINT_PACKED_BYTES = HINT_WEIGHT_LIMIT + HINT_ROWS
HINT_BITMAP_BYTES = HINT_ROWS * DEGREE // 8

_UNSIGNED = push(b'\x00') + asm('OP_CAT OP_BIN2NUM')


@cache
def response_decode_script(*, signed=False, reuse_constants=False):
    """Replace packed z with four range-checked polynomials of three-byte coefficients."""
    code = bytearray(asm('OP_SIZE') + number(RESPONSE_PACKED_BYTES) + asm('OP_NUMEQUALVERIFY'))
    if signed and reuse_constants:
        return bytes(code) + _signed_response_with_constants()
    code += asm('OP_0 OP_TOALTSTACK')

    radix = number(1 << RESPONSE_BITS)
    # Decode four little-endian coefficients from each nine-byte group.
    begin_group = asm('OP_9 OP_SPLIT OP_SWAP') + _UNSIGNED
    residue = number(GAMMA1) + asm('OP_SWAP OP_SUB OP_DUP OP_ABS')
    residue += number(RESPONSE_NORM_LIMIT) + asm('OP_LESSTHAN OP_VERIFY')
    if not signed:
        residue += number(MODULUS) + asm('OP_ADD') + number(MODULUS) + asm('OP_MOD')
    residue += number(COEFFICIENT_BYTES) + asm('OP_NUM2BIN')
    residue += asm('OP_FROMALTSTACK OP_SWAP OP_CAT OP_TOALTSTACK')
    coefficient = asm('OP_DUP') + radix + asm('OP_MOD') + residue + radix + asm('OP_DIV')
    code += (begin_group + coefficient * 3 + residue) * (RESPONSE_COUNT * DEGREE // 4)
    return bytes(code) + asm('OP_DROP OP_FROMALTSTACK')


def _signed_response_with_constants():
    # Keep gamma1, the strict norm bound and the input radix under the
    # unread bytes. The accumulated output stays on the altstack.
    code = asm('OP_TOALTSTACK') + number(GAMMA1) + number(RESPONSE_NORM_LIMIT)
    code += number(1 << RESPONSE_BITS) + asm('OP_FROMALTSTACK OP_0 OP_TOALTSTACK')
    begin = asm('OP_9 OP_SPLIT OP_SWAP') + _UNSIGNED

    def checked_coefficient(depth):
        # Duplicating z for ABS puts the norm bound at the old gamma1 depth.
        copy_constant = number(depth) + asm('OP_PICK')
        return (copy_constant + asm('OP_SWAP OP_SUB OP_DUP OP_ABS') + copy_constant
                + asm('OP_LESSTHAN OP_VERIFY OP_3 OP_NUM2BIN OP_FROMALTSTACK OP_SWAP OP_CAT OP_TOALTSTACK'))

    low = asm('OP_DUP OP_3 OP_PICK OP_MOD') + checked_coefficient(5) + asm('OP_2 OP_PICK OP_DIV')
    group = begin + low * 3 + checked_coefficient(4)
    code += group * (RESPONSE_COUNT * DEGREE // 4)
    return code + asm('OP_2DROP OP_2DROP OP_FROMALTSTACK')


@cache
def packed_response_check_script(parameters=ML_DSA_44):
    """Verify the strict norm bound while preserving the wire encoding."""
    width = parameters.response_bytes
    bits = parameters.response_bits
    lanes_per_pattern = 8 // gcd(bits, 8)
    pattern_bytes = lanes_per_pattern * bits // 8
    lanes = sum(1 << (bits * i) for i in range(lanes_per_pattern))
    repeat = tile_top(width // pattern_bytes)
    trim = number(width + 1) + asm('OP_NUM2BIN') + number(width) + asm('OP_SPLIT OP_DROP')

    # Encode just the shortest byte-aligned pattern and tile it across z.
    def repeated_bytes(value):
        return push((value * lanes).to_bytes(pattern_bytes, 'little')) + repeat

    code = asm('OP_SIZE') + number(width) + asm('OP_NUMEQUALVERIFY OP_DUP OP_TOALTSTACK')
    code += repeated_bytes(parameters.gamma1)
    code += repeated_bytes(parameters.beta + 1) + asm('OP_BIN2NUM')
    code += repeated_bytes(parameters.response_norm_limit) + asm('OP_BIN2NUM')
    code += asm('OP_FROMALTSTACK')

    # [original response, guard bits, lower bound, upper bound, response copy].
    # The highest bit stops borrows at every lane, including across polynomials.
    code += asm('OP_DUP OP_4 OP_PICK OP_OR') + _UNSIGNED
    # A lane with that bit clear must have its low part at least minimum.
    code += asm('OP_DUP OP_4 OP_PICK OP_SUB') + trim
    code += asm('OP_2 OP_PICK OP_OR OP_5 OP_PICK OP_AND OP_5 OP_PICK OP_EQUALVERIFY')
    # A lane with that bit set must have its low part below the upper bound.
    code += asm('OP_2 OP_PICK OP_SUB') + trim + asm('OP_AND OP_3 OP_PICK OP_AND')
    return code + _UNSIGNED + asm('OP_0 OP_NUMEQUALVERIFY OP_2DROP OP_DROP')


@cache
def hint_decode_script(*, compact=True, sparse=False, parameters=ML_DSA_44):
    """Decode HintBitPack into bitmaps or ordered two-byte global indices."""
    code = bytearray(asm('OP_SIZE') + number(parameters.hint_weight + parameters.rows) + asm('OP_NUMEQUALVERIFY'))
    code += number(parameters.hint_weight) + asm('OP_SPLIT')
    if compact or sparse:
        return bytes(code) + _compact_hint_decode(sparse=sparse, parameters=parameters)
    if parameters != ML_DSA_44:
        raise ValueError("historical hint decoder requires ML-DSA-44")
    code += asm('OP_0')

    # [remaining indices, remaining endpoints, previous endpoint] enters each
    # row. Validate the next endpoint and split off the indices it covers.
    row = bytearray(asm('OP_SWAP OP_1 OP_SPLIT OP_SWAP') + _UNSIGNED)
    row += asm('OP_DUP OP_0') + number(HINT_WEIGHT_LIMIT + 1) + asm('OP_WITHIN OP_VERIFY')
    row += asm('OP_DUP OP_3 OP_PICK OP_GREATERTHANOREQUAL OP_VERIFY')
    row += asm('OP_DUP OP_3 OP_ROLL OP_SUB OP_3 OP_ROLL OP_SWAP OP_SPLIT')
    row += asm('OP_SWAP OP_TOALTSTACK OP_ROT OP_ROT OP_FROMALTSTACK')
    row += push(bytes(DEGREE // 8)) + asm('OP_1NEGATE OP_ROT')

    # The top three items are [bitmap, last index, unprocessed row bytes].
    # For each occupied slot, the row index must strictly increase. Empty
    # slots simply skip the body for the remainder of this unrolled row.
    index = asm('OP_SIZE OP_0NOTEQUAL OP_IF OP_1 OP_SPLIT OP_SWAP') + _UNSIGNED
    index += asm('OP_DUP OP_3 OP_PICK OP_GREATERTHAN OP_VERIFY OP_ROT OP_DROP')
    # Byte-vector shift order is MSB-first. Flip the low three bits of the
    # shift distance to place the bit in LSB-first order inside each byte.
    index += asm('OP_DUP OP_2 OP_NUM2BIN') + push(b'\x07\x00') + asm('OP_XOR OP_BIN2NUM')
    most_significant_bit = b'\x80' + bytes(DEGREE // 8 - 1)
    index += push(most_significant_bit) + asm('OP_SWAP OP_RSHIFT')
    index += asm('OP_3 OP_ROLL OP_OR OP_ROT OP_ROT OP_SWAP OP_ENDIF')
    row += index * HINT_WEIGHT_LIMIT + asm('OP_2DROP OP_TOALTSTACK')
    code += row * HINT_ROWS

    # Padding is a byte-string equality check. Numeric zero would also admit
    # a final 0x80 byte under Script signed-magnitude decoding.
    code += asm('OP_2DROP OP_SIZE OP_0 OP_SWAP OP_NUM2BIN OP_EQUALVERIFY')
    code += asm('OP_FROMALTSTACK')
    code += asm('OP_FROMALTSTACK OP_SWAP OP_CAT') * (HINT_ROWS - 1)
    return bytes(code)


def _compact_hint_decode(*, sparse, parameters):
    # Check the ordered unsigned endpoints and the unused tail of the index array.
    endpoint = asm('OP_1 OP_SPLIT OP_SWAP') + _UNSIGNED + asm('OP_SWAP')
    code = endpoint * (parameters.rows - 1) + _UNSIGNED
    code += asm('OP_DUP') + number(parameters.hint_weight) + asm('OP_LESSTHANOREQUAL OP_VERIFY')
    for depth in range(parameters.rows - 1, 1, -1):
        code += (number(depth) + asm('OP_PICK')) * 2 + asm('OP_LESSTHANOREQUAL OP_VERIFY')
    code += asm('OP_2DUP OP_LESSTHANOREQUAL OP_VERIFY') + number(parameters.rows)
    code += asm('OP_ROLL OP_SWAP OP_SPLIT')
    code += asm('OP_SIZE OP_0 OP_SWAP OP_NUM2BIN OP_EQUALVERIFY')
    if sparse:
        return code + asm('OP_SIZE OP_SWAP OP_TOALTSTACK') + _sparse_hint_indices(parameters)

    # [earlier endpoints, msb, cursor, output, previous index, remaining].
    # Global indices increase across row boundaries, including empty rows.
    bitmap_bytes = parameters.rows * DEGREE // 8
    code += asm('OP_TOALTSTACK')
    code += push(b'\x80' + bytes(bitmap_bytes - 1))
    code += asm('OP_0 OP_0') + number(bitmap_bytes) + asm('OP_NUM2BIN')
    code += asm('OP_1NEGATE OP_FROMALTSTACK')
    index = asm('OP_SIZE OP_0NOTEQUAL OP_IF OP_1 OP_SPLIT OP_SWAP') + _UNSIGNED
    index += asm('OP_4 OP_PICK OP_7 OP_PICK OP_GREATERTHANOREQUAL')
    for depth in range(9, 9 + parameters.rows - 2):
        index += asm('OP_5 OP_PICK') + number(depth)
        index += asm('OP_PICK OP_GREATERTHANOREQUAL OP_ADD')
    index += number(DEGREE) + asm('OP_MUL OP_ADD OP_DUP OP_3 OP_PICK OP_GREATERTHAN OP_VERIFY OP_ROT OP_DROP')
    index += asm('OP_DUP OP_2 OP_NUM2BIN')
    # Convert the global index to a big-endian shift count for a LSB-first bitmap.
    index += push(b'\x07\x00') + asm('OP_XOR OP_BIN2NUM')
    index += asm('OP_5 OP_PICK OP_SWAP OP_RSHIFT OP_3 OP_ROLL OP_OR')
    index += asm('OP_ROT OP_ROT OP_SWAP')
    index += asm('OP_TOALTSTACK OP_TOALTSTACK OP_SWAP OP_1ADD OP_SWAP '
                 'OP_FROMALTSTACK OP_FROMALTSTACK OP_ENDIF')
    code += index * parameters.hint_weight
    code += asm('OP_2DROP OP_TOALTSTACK')
    remaining = parameters.rows + 1
    code += asm('OP_2DROP') * (remaining // 2) + asm('OP_DROP') * (remaining % 2)
    return code + asm('OP_FROMALTSTACK')


def _sparse_hint_indices(parameters):
    """Pair each occupied hint byte with its row byte and check ascending order."""
    # Turn validated cumulative endpoints into one row byte per occupied slot.
    # A zero-width row contributes an empty string, including at either end.
    code = bytearray(asm('OP_0'))
    tile = tile_top(parameters.hint_weight)
    for row in reversed(range(1, parameters.rows)):
        code += asm('OP_SWAP OP_2 OP_PICK OP_SUB')
        code += number(row) + tile + asm('OP_SWAP OP_SPLIT OP_DROP OP_SWAP OP_CAT')
    code += asm('OP_SWAP OP_0 OP_SWAP OP_NUM2BIN OP_SWAP OP_CAT')
    code += asm('OP_0 OP_1NEGATE OP_FROMALTSTACK')

    # The state is [row bytes, output, previous index, index bytes]. Each
    # pair is already a nonnegative two-byte little-endian global index.
    index = asm('OP_SIZE OP_0NOTEQUAL OP_IF OP_1 OP_SPLIT OP_SWAP')
    index += asm('OP_4 OP_ROLL OP_1 OP_SPLIT OP_TOALTSTACK OP_CAT OP_DUP OP_BIN2NUM')
    index += asm('OP_DUP OP_4 OP_PICK OP_GREATERTHAN OP_VERIFY OP_3 OP_ROLL OP_DROP')
    index += asm('OP_TOALTSTACK OP_ROT OP_SWAP OP_CAT OP_FROMALTSTACK OP_ROT')
    index += asm('OP_FROMALTSTACK OP_SWAP OP_2SWAP OP_ROT OP_ENDIF')
    return bytes(code) + index * parameters.hint_weight + asm('OP_2DROP OP_NIP')


@cache
def signature_decode_script(*, compact=True, signed_response=False, sparse_hints=False, packed_response=False,
                            parameters=ML_DSA_44):
    """Split a signature into c-tilde, checked z, and decoded hints."""
    if not packed_response and parameters != ML_DSA_44:
        raise ValueError("historical response decoder requires ML-DSA-44")
    code = asm('OP_SIZE') + number(parameters.signature_bytes) + asm('OP_NUMEQUALVERIFY')
    code += number(parameters.challenge_bytes) + asm('OP_SPLIT')
    code += number(parameters.response_bytes) + asm('OP_SPLIT')
    response = (packed_response_check_script(parameters) if packed_response else
                response_decode_script(signed=signed_response, reuse_constants=sparse_hints))
    hints = hint_decode_script(compact=compact, sparse=sparse_hints, parameters=parameters)
    return code + hints + asm('OP_TOALTSTACK') + response + asm('OP_FROMALTSTACK')
