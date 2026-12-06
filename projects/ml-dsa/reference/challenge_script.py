"""ML-DSA SampleInBall with an explicit Script XOF budget."""

from functools import cache
from pathlib import Path

from fourthgraph.wallet.ml_dsa.fips204 import CHALLENGE_SIGN_BYTES, ML_DSA_44, SAMPLE_IN_BALL_BYTES
from shake_script import shake256_script
from fourthgraph.bsv.script import asm, number, push
from fourthgraph.compiler.script_builder import ScriptBuilder
from fourthgraph.wallet.ml_dsa.polynomial import DEGREE, MODULUS

_COEFFICIENT_BYTES = 3
_UNSIGNED = push(b'\x00') + asm('OP_CAT OP_BIN2NUM')
_SAMPLER_SOURCE = Path(__file__).resolve().parents[1] / "forth" / "sample-in-ball.fth"


@cache
def _sample_stream_builder():
    return ScriptBuilder.from_file(_SAMPLER_SOURCE)


def _replace_lane(lane_bytes, scale):
    # Suffix P, index, replacement -> P with that lane replaced.
    return (asm('OP_TOALTSTACK') + scale + asm('OP_SPLIT') + lane_bytes
            + asm('OP_SPLIT OP_NIP OP_FROMALTSTACK OP_SWAP OP_CAT OP_CAT'))


def _sample_byte(width, *, signed):
    lane_bytes = number(width)
    scale = b'' if signed else lane_bytes + asm('OP_MUL')
    replace_lane = _replace_lane(lane_bytes, scale)
    # Entry: remaining stream, sign bits, polynomial, next index.
    code = asm('OP_DUP') + number(DEGREE) + asm('OP_LESSTHAN OP_IF')
    code += asm('OP_3 OP_ROLL OP_1 OP_SPLIT OP_SWAP') + push(b'\x00')
    code += asm('OP_CAT OP_BIN2NUM OP_TOALTSTACK OP_2SWAP OP_3 OP_ROLL OP_FROMALTSTACK')
    # The candidate is accepted only when it is no greater than i.
    code += asm('OP_2DUP OP_LESSTHAN OP_NOTIF')
    code += asm('OP_2 OP_PICK OP_OVER') + scale + asm('OP_SPLIT OP_NIP') + lane_bytes + asm('OP_SPLIT OP_DROP')
    # Copy P[j] into P[i] before replacing P[j].
    code += asm('OP_TOALTSTACK OP_2 OP_PICK OP_2 OP_PICK OP_FROMALTSTACK') + replace_lane
    code += asm('OP_3 OP_ROLL OP_DROP OP_2 OP_ROLL OP_TOALTSTACK OP_SWAP')
    code += asm('OP_2 OP_PICK OP_2 OP_MOD OP_IF') + number(-1 if signed else MODULUS - 1)
    code += asm('OP_ELSE OP_1 OP_ENDIF') + lane_bytes + asm('OP_NUM2BIN') + replace_lane
    code += asm('OP_SWAP OP_2 OP_DIV OP_SWAP OP_FROMALTSTACK OP_1ADD')
    return code + asm('OP_ELSE OP_DROP OP_ENDIF OP_ENDIF')


@cache
def sample_from_stream_script(*, signed=False, search=False, find_by_borrow=False, parameters=ML_DSA_44):
    """Decode a SHAKE256 prefix into three-byte residues or one-byte signed coefficients."""
    if search and signed and find_by_borrow:
        first = DEGREE - parameters.challenge_weight
        assert 128 <= first < DEGREE
        return _sample_stream_builder().emit("ml-dsa-sample-stream", b"", first)
    width = 1 if signed else _COEFFICIENT_BYTES
    shape = asm('OP_SIZE') + number(SAMPLE_IN_BALL_BYTES) + asm('OP_NUMEQUALVERIFY')
    if search and signed:
        return shape + _search_sample_script(parameters.challenge_weight)
    shape += number(CHALLENGE_SIGN_BYTES) + asm('OP_SPLIT OP_SWAP')
    shape += _UNSIGNED + asm('OP_0')
    shape += number(DEGREE * width) + asm('OP_NUM2BIN') + number(DEGREE - parameters.challenge_weight)
    draws = _sample_byte(width, signed=signed) * (SAMPLE_IN_BALL_BYTES - CHALLENGE_SIGN_BYTES)
    # Discard all sampler state before returning the one exhaustion error.
    end = number(DEGREE) + asm('OP_NUMEQUAL OP_IF OP_NIP OP_NIP '
                               'OP_ELSE OP_2DROP OP_DROP OP_0 OP_VERIFY OP_ENDIF')
    return shape + draws + end


def _search_sample_script(challenge_weight):
    """Keep the binary-search sampler available for earlier fixtures."""
    first = DEGREE - challenge_weight
    assert DEGREE == 256 and 128 <= first < DEGREE
    assert SAMPLE_IN_BALL_BYTES - CHALLENGE_SIGN_BYTES < DEGREE
    width = number(DEGREE)
    fit = number(DEGREE + 1) + asm('OP_NUM2BIN') + width + asm('OP_SPLIT OP_DROP')

    # [guard mask, byte multiplier, padding, signs, active polynomial prefix, unread draws].
    code = asm('OP_TOALTSTACK')
    for seed in (push(b'\x80'), asm('OP_1'), push(b'\xff')):
        code += seed + asm('OP_DUP OP_CAT') * (DEGREE.bit_length() - 1)
    code += asm('OP_FROMALTSTACK OP_8 OP_SPLIT OP_SWAP') + _UNSIGNED
    code += asm('OP_0') + number(first) + asm('OP_NUM2BIN OP_ROT')

    # Fill unread positions with 0xff, which rejects for i below 255.
    # The guard bit permits subtraction without borrowing across bytes.
    # Keeping it set in both x and the difference marks each x above i.
    padded = asm('OP_DUP OP_4 OP_PICK OP_CAT') + width + asm('OP_SPLIT OP_DROP')
    test = asm('OP_DUP OP_7 OP_PICK OP_OR') + _UNSIGNED
    accepted_mask = fit + asm('OP_AND OP_6 OP_PICK OP_AND OP_6 OP_PICK OP_XOR OP_1 OP_RSHIFT')
    # Indicators are now 0x40 so their high bit cannot become a numeric sign.
    search = asm('OP_DUP OP_BIN2NUM OP_0NOTEQUAL OP_VERIFY OP_0 OP_SWAP')
    for level in reversed(range(DEGREE.bit_length() - 1)):
        half = number(1 << level)
        search += half + asm('OP_SPLIT OP_SWAP OP_DUP OP_BIN2NUM OP_0NOTEQUAL OP_IF OP_NIP')
        search += asm('OP_ELSE OP_DROP OP_SWAP') + half + asm('OP_ADD OP_SWAP OP_ENDIF')
    search += asm('OP_DROP')

    # Consume up to and including the first acceptable byte. The last
    # selection accepts every byte, but still requires a remaining draw.
    read = asm('OP_SPLIT OP_NIP OP_1 OP_SPLIT OP_SWAP') + _UNSIGNED
    # Append the sign at i, then exchange it with the coefficient at j.
    # When j equals i the suffix contains only the new sign.
    update = asm('OP_SWAP OP_TOALTSTACK OP_ROT OP_DUP OP_2 OP_DIV OP_TOALTSTACK')
    update += asm('OP_2 OP_MOD OP_IF OP_1NEGATE OP_ELSE OP_1 OP_ENDIF')
    update += asm('OP_ROT OP_SWAP OP_CAT OP_SWAP OP_SPLIT OP_SIZE OP_1SUB OP_DUP OP_0NOTEQUAL OP_IF')
    update += asm('OP_SPLIT OP_SWAP OP_1 OP_SPLIT OP_SWAP OP_CAT OP_CAT OP_ELSE OP_DROP OP_ENDIF')
    update += asm('OP_CAT OP_FROMALTSTACK OP_SWAP OP_FROMALTSTACK')
    for i in range(first, DEGREE):
        if i == DEGREE - 1:
            code += asm('OP_0')
        else:
            threshold = number(i - 127) + asm('OP_7 OP_PICK OP_MUL OP_SUB')
            code += padded + test + threshold + accepted_mask + search
        code += read + update
    return code + asm('OP_DROP OP_TOALTSTACK OP_2DROP OP_2DROP OP_FROMALTSTACK')


@cache
def sample_in_ball_script(*, compact=True, optimize=True, packed_rows=True, packed_state=True,
                          stream_rows=True, vector_bytes=False, direct_absorb=False, signed=False,
                          search=False, find_by_borrow=False, parameters=ML_DSA_44):
    """Replace the encoded challenge with the packed coefficients of c."""
    shake = shake256_script(parameters.challenge_bytes, SAMPLE_IN_BALL_BYTES, compact=compact, optimize=optimize,
                            packed_rows=packed_rows, packed_state=packed_state, stream_rows=stream_rows,
                            vector_bytes=vector_bytes, direct_absorb=direct_absorb)
    return shake + sample_from_stream_script(signed=signed, search=search, find_by_borrow=find_by_borrow,
                                             parameters=parameters)
