"""Pure ML-DSA reference verification for byte-aligned public messages."""

from dataclasses import dataclass
from hashlib import shake_128, shake_256
from hmac import compare_digest

from polynomial import DEGREE, MODULUS, inverse_ntt, ntt

CHALLENGE_SIGN_BYTES = 8
# FIPS 204, Appendix C, Table 3, including the bytes reserved for signs.
SAMPLE_IN_BALL_BYTES = 221
_D = 13
_T1_WIDTH = 10


@dataclass(frozen=True)
class Parameters:
    name: str
    oid_suffix: int
    rows: int
    columns: int
    challenge_bytes: int
    challenge_weight: int
    gamma1: int
    gamma2: int
    beta: int
    hint_weight: int

    @property
    def public_key_bytes(self):
        return 32 + self.rows * DEGREE * _T1_WIDTH // 8

    @property
    def response_bits(self):
        return self.gamma1.bit_length()

    @property
    def response_bytes(self):
        return self.columns * DEGREE * self.response_bits // 8

    @property
    def response_norm_limit(self):
        return self.gamma1 - self.beta

    @property
    def signature_bytes(self):
        return self.challenge_bytes + self.response_bytes + self.hint_weight + self.rows

    @property
    def high_modulus(self):
        return (MODULUS - 1) // (2 * self.gamma2)

    @property
    def high_bits(self):
        return (self.high_modulus - 1).bit_length()


# FIPS 204 Tables 1 and 2 and the id-ml-dsa-* algorithm identifiers.
ML_DSA_44 = Parameters(
    "ML-DSA-44", oid_suffix=17, rows=4, columns=4, challenge_bytes=32, challenge_weight=39,
    gamma1=1 << 17, gamma2=(MODULUS - 1) // 88, beta=78, hint_weight=80,
)
ML_DSA_65 = Parameters(
    "ML-DSA-65", oid_suffix=18, rows=6, columns=5, challenge_bytes=48, challenge_weight=49,
    gamma1=1 << 19, gamma2=(MODULUS - 1) // 32, beta=196, hint_weight=55,
)
ML_DSA_87 = Parameters(
    "ML-DSA-87", oid_suffix=19, rows=8, columns=7, challenge_bytes=64, challenge_weight=60,
    gamma1=1 << 19, gamma2=(MODULUS - 1) // 32, beta=120, hint_weight=75,
)
PARAMETER_SETS = (ML_DSA_44, ML_DSA_65, ML_DSA_87)
_PARAMETERS_BY_KEY_SIZE = {parameters.public_key_bytes: parameters for parameters in PARAMETER_SETS}

# Existing ML-DSA-44 fixtures and historical script builders use these names.
PUBLIC_KEY_BYTES = ML_DSA_44.public_key_bytes
SIGNATURE_BYTES = ML_DSA_44.signature_bytes
CHALLENGE_BYTES = ML_DSA_44.challenge_bytes
CHALLENGE_WEIGHT = ML_DSA_44.challenge_weight
RESPONSE_BITS = ML_DSA_44.response_bits
GAMMA1 = ML_DSA_44.gamma1
RESPONSE_NORM_LIMIT = ML_DSA_44.response_norm_limit
_GAMMA2 = ML_DSA_44.gamma2


def parameters_for_key(public_key):
    """Identify the parameter set from the expected raw public key."""
    parameters = _PARAMETERS_BY_KEY_SIZE.get(len(public_key)) if isinstance(public_key, bytes) else None
    if parameters is None:
        raise ValueError("ML-DSA public key must be 1,312, 1,952, or 2,592 bytes")
    return parameters


def _unpack(data, count, width):
    packed = int.from_bytes(data, "little")
    mask = (1 << width) - 1
    return [(packed >> (index * width)) & mask for index in range(count)]


def _pack(coefficients, width):
    packed = sum(value << (index * width) for index, value in enumerate(coefficients))
    return packed.to_bytes(len(coefficients) * width // 8, "little")


def _hints(encoded, parameters=ML_DSA_44):
    """HintBitUnpack with per-polynomial index ordering and zero padding."""
    hints = []
    start = 0
    for end in encoded[parameters.hint_weight:]:
        if not start <= end <= parameters.hint_weight:
            return None
        indices = encoded[start:end]
        if any(left >= right for left, right in zip(indices, indices[1:])):
            return None
        hints.append(frozenset(indices))
        start = end
    if any(encoded[start:parameters.hint_weight]):
        return None
    return hints


def _squeeze(xof, width):
    """Adapt hashlib's prefix-based XOF API to incremental squeeze blocks."""
    offset = 0
    while True:
        end = offset + width
        yield xof.digest(end)[offset:end]
        offset = end


def _matrix_entry(seed, row, column):
    # RejNTTPoly(ρ || IntegerToBytes(column,1) || IntegerToBytes(row,1)).
    coefficients = []
    for block in _squeeze(shake_128(seed + bytes((column, row))), 168):
        for offset in range(0, len(block), 3):
            candidate = int.from_bytes(block[offset:offset + 3], "little") & 0x7F_FFFF
            if candidate < MODULUS:
                coefficients.append(candidate)
                if len(coefficients) == DEGREE:
                    return coefficients


def sample_challenge(challenge, parameters=ML_DSA_44):
    """SampleInBall from SHAKE256, with the first 64 bits as sign bits."""
    if not isinstance(challenge, bytes) or len(challenge) != parameters.challenge_bytes:
        raise ValueError(f"{parameters.name} challenge must be {parameters.challenge_bytes} bytes")
    stream = shake_256(challenge).digest(SAMPLE_IN_BALL_BYTES)
    signs = int.from_bytes(stream[:CHALLENGE_SIGN_BYTES], "little")
    draws = iter(stream[CHALLENGE_SIGN_BYTES:])
    polynomial = [0] * DEGREE
    for index in range(DEGREE - parameters.challenge_weight, DEGREE):
        sample = next((value for value in draws if value <= index), None)
        if sample is None:
            raise ValueError("SampleInBall exhausted its SHAKE stream")
        polynomial[index] = polynomial[sample]
        polynomial[sample] = 1 - 2 * (signs & 1)
        signs >>= 1
    return polynomial


def _use_hint(coefficient, hint, parameters=ML_DSA_44):
    modulus = 2 * parameters.gamma2
    low = coefficient % modulus
    if low > parameters.gamma2:
        low -= modulus
    if coefficient - low == MODULUS - 1:
        high = 0
        low -= 1
    else:
        high = (coefficient - low) // modulus
    if hint:
        high = (high + (1 if low > 0 else -1)) % parameters.high_modulus
    return high


def verification_key_rows(public_key):
    """Return the NTT-domain rows [-NTT(t1*2^d), A_hat] for a fixed key."""
    parameters = parameters_for_key(public_key)
    seed = public_key[:32]
    t1 = _unpack(public_key[32:], parameters.rows * DEGREE, _T1_WIDTH)
    for row in range(parameters.rows):
        scaled_t1 = [value << _D for value in t1[row * DEGREE:(row + 1) * DEGREE]]
        scaled_t1_ntt = [(-value) % MODULUS for value in ntt(scaled_t1)]
        yield [scaled_t1_ntt, *(_matrix_entry(seed, row, column) for column in range(parameters.columns))]


def scaled_verification_key_rows(public_key):
    """Fold inverse NTT's final scale into the fixed public-key rows."""
    scale = pow(DEGREE, -1, MODULUS)
    return [
        [tuple(value * scale % MODULUS for value in column) for column in row]
        for row in verification_key_rows(public_key)
    ]


def verification_equation(public_key, challenge_polynomial, response_polynomials):
    """Reconstruct the rows of A*z - c*t1*2^d in coefficient order."""
    inputs_ntt = [ntt(polynomial) for polynomial in (challenge_polynomial, *response_polynomials)]
    for row in verification_key_rows(public_key):
        product = [0] * DEGREE
        for fixed, values in zip(row, inputs_ntt, strict=True):
            for index, (left, right) in enumerate(zip(fixed, values, strict=True)):
                product[index] += left * right
        yield inverse_ntt([value % MODULUS for value in product])


def pure_message_prefix(public_key, context):
    """Return tr and the Pure ML-DSA context prefix for the input to mu."""
    return shake_256(public_key).digest(64) + bytes((0, len(context))) + context


def verify(public_key, message, signature, *, context=b""):
    """Verify a FIPS 204 Pure ML-DSA signature over byte strings."""
    if not all(isinstance(value, bytes) for value in (public_key, message, signature, context)):
        return False
    parameters = _PARAMETERS_BY_KEY_SIZE.get(len(public_key))
    if parameters is None or len(signature) != parameters.signature_bytes or len(context) > 255:
        return False

    challenge = signature[:parameters.challenge_bytes]
    hint_offset = parameters.challenge_bytes + parameters.response_bytes
    hints = _hints(signature[hint_offset:], parameters)
    if hints is None:
        return False
    packed_response = signature[parameters.challenge_bytes:hint_offset]
    z = [parameters.gamma1 - value for value in
         _unpack(packed_response, parameters.columns * DEGREE, parameters.response_bits)]
    if any(abs(coefficient) >= parameters.response_norm_limit for coefficient in z):
        return False

    mu = shake_256(pure_message_prefix(public_key, context) + message).digest(64)
    response = [z[column * DEGREE:(column + 1) * DEGREE] for column in range(parameters.columns)]
    try:
        challenge_polynomial = sample_challenge(challenge, parameters)
    except ValueError:
        return False
    equation = verification_equation(public_key, challenge_polynomial, response)
    encoded_high_bits = bytearray()
    for row, hint_positions in zip(equation, hints, strict=True):
        high_bits = [
            _use_hint(value, index in hint_positions, parameters)
            for index, value in enumerate(row)
        ]
        encoded_high_bits += _pack(high_bits, parameters.high_bits)
    expected = shake_256(mu + encoded_high_bits).digest(parameters.challenge_bytes)
    return compare_digest(challenge, expected)
