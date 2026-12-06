"""Link and recognize precompiled ML-DSA payment locks without a Script compiler."""

from functools import lru_cache
from itertools import chain

from fourthgraph._paths import CHECKOUT
from fourthgraph.bsv.script import asm, number, push

from .fips204 import parameters_for_key, pure_message_prefix, scaled_verification_key_rows
from .polynomial import DEGREE
from .template_artifact import load_artifact


TEMPLATE_DIR = CHECKOUT / "projects/ml-dsa/versions/v0.19.0/templates"
SLOT = asm("OP_RESERVED")
_KEY_TAG = b"4thGraph/ML-DSA/payment\x01"
_DROP = asm("OP_DROP")
_SCRIPT_CODE_TAG = asm("OP_2 OP_DROP OP_NOP")
ORDINARY_CODE = _SCRIPT_CODE_TAG + asm("OP_ENDIF OP_CHECKSIG")
COMPANION_CODE = _SCRIPT_CODE_TAG + asm("OP_IF OP_CHECKSIGVERIFY OP_ELSE OP_CODESEPARATOR") + ORDINARY_CODE


def artifact_path(parameters):
    return TEMPLATE_DIR / f"{parameters.name.lower()}.zlib"


@lru_cache(maxsize=3)
def _template(parameters):
    artifact = load_artifact(artifact_path(parameters))
    pointwise_count = DEGREE * parameters.rows * (parameters.columns + 1)
    if len(artifact.offsets) != pointwise_count + 1 or any(
        artifact.script[offset:offset + 1] != SLOT for offset in artifact.offsets
    ):
        raise ValueError(f"invalid {parameters.name} payment template slots")
    return artifact


def key_header(public_key):
    template = _template(parameters_for_key(public_key))
    return push(_KEY_TAG + bytes.fromhex(template.template_hash) + public_key) + _DROP


def pointwise_values(public_key):
    """Yield reduced coefficients in payment-template order."""
    rows = scaled_verification_key_rows(public_key)
    for coefficient in range(DEGREE):
        for row in reversed(rows):
            for column in row:
                yield column[coefficient]


@lru_cache(maxsize=16)
def _link(parameters, public_key):
    artifact = _template(parameters)
    operands = chain(map(number, pointwise_values(public_key)), (push(pure_message_prefix(public_key, b"")),))
    lock = bytearray(key_header(public_key))
    start = 0
    for offset, operand in zip(artifact.offsets, operands, strict=True):
        lock.extend(artifact.script[start:offset])
        lock.extend(operand)
        start = offset + 1
    lock.extend(artifact.script[start:])
    return bytes(lock)


def locking_script(public_key):
    """Fill the public key's data slots in its precompiled payment template."""
    return _link(parameters_for_key(public_key), public_key)


def recognize_lock(script, expected_key=None):
    """Return the embedded public key and template identity after matching the full lock."""
    # Every profile encodes its tagged key with a canonical PUSHDATA2.
    if not isinstance(script, bytes) or script[:1] != b"\x4d":
        return None
    end = 3 + int.from_bytes(script[1:3], "little")
    hash_start = 3 + len(_KEY_TAG)
    key_start = hash_start + 32
    if script[3:hash_start] != _KEY_TAG or script[end:end + 1] != _DROP:
        return None
    public_key = script[key_start:end]
    if expected_key is not None and expected_key != public_key:
        return None
    try:
        parameters = parameters_for_key(public_key)
    except ValueError:
        return None
    template_hash = _template(parameters).template_hash
    if script[hash_start:key_start].hex() != template_hash or script != _link(parameters, public_key):
        return None
    return {
        "template": f"pure-{parameters.name.lower()}",
        "publicKey": public_key.hex(),
        "templateSha256": template_hash,
    }


def matches_lock(script, public_key):
    """Match the canonical lock for the authenticated public key."""
    return script == locking_script(public_key)
