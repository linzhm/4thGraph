"""Link and recognize precompiled ML-DSA payment locks without a Script compiler."""

from functools import lru_cache
from itertools import chain
from pathlib import Path

from fourthgraph._paths import CHECKOUT
from fourthgraph.bsv.script import asm, number, push
from fourthgraph.bsv.script_template import reserved_slot_offsets

from .fips204 import _pack, parameters_for_key, pure_message_prefix, scaled_verification_key_rows, verification_key_rows
from .polynomial import DEGREE, inverse_ntt
from .template_artifact import (
    POINTWISE_TEMPLATE_TAG, POLYNOMIAL_TEMPLATE_TAG, POLYNOMIAL_T1_TEMPLATE_TAG, decode_artifact, load_artifact,
)


TEMPLATE_DIR = CHECKOUT / "projects/ml-dsa/versions/v0.24.0/templates"
_KEY_TAG = b"4thGraph/ML-DSA/payment\x01"
_DROP = asm("OP_DROP")
_SCRIPT_CODE_TAG = asm("OP_2 OP_DROP OP_NOP")
ORDINARY_CODE = _SCRIPT_CODE_TAG + asm("OP_ENDIF OP_CHECKSIG")
COMPANION_CODE = _SCRIPT_CODE_TAG + asm("OP_IF OP_CHECKSIGVERIFY OP_ELSE OP_CODESEPARATOR") + ORDINARY_CODE


def artifact_path(parameters):
    return TEMPLATE_DIR / f"{parameters.name.lower()}.zlib"


def _key_operand_count(parameters, storage_tag):
    """Count the public-key operands in a payment template layout."""
    if storage_tag == POINTWISE_TEMPLATE_TAG:
        return DEGREE * (parameters.columns + 1)
    if storage_tag == POLYNOMIAL_TEMPLATE_TAG:
        return parameters.rows * (parameters.columns + 1)
    if storage_tag == POLYNOMIAL_T1_TEMPLATE_TAG:
        return parameters.rows * parameters.columns
    raise ValueError("unknown Script template artifact tag")


def _checked_template(parameters, artifact):
    count = _key_operand_count(parameters, artifact.storage_tag)
    if len(artifact.offsets) != count + 1 or artifact.offsets != reserved_slot_offsets(artifact.script):
        raise ValueError(f"invalid {parameters.name} payment template slots")
    return artifact


@lru_cache(maxsize=3)
def _template(parameters):
    return _checked_template(parameters, load_artifact(artifact_path(parameters)))


def read_payment_template(parameters, path):
    """Read a compiled template snapshot for one ML-DSA parameter set."""
    return _checked_template(parameters, decode_artifact(Path(path).read_bytes()))


def _key_header(public_key, template):
    header = push(_KEY_TAG + bytes.fromhex(template.template_hash) + public_key)
    # The TP4 body consumes t1 from the tagged key on the stack.
    return header if template.storage_tag == POLYNOMIAL_T1_TEMPLATE_TAG else header + _DROP


def key_header(public_key):
    return _key_header(public_key, _template(parameters_for_key(public_key)))


def pointwise_columns(public_key):
    """Pack one column at each frequency with row zero in the lowest 24 bits."""
    rows = scaled_verification_key_rows(public_key)
    columns = tuple(zip(*rows, strict=True))
    for coefficient in range(DEGREE):
        for column in columns:
            yield sum(row[coefficient] << (24 * index) for index, row in enumerate(column))


def key_polynomials(public_key, *, include_t1=True):
    """Yield canonical coefficient-domain rows, three little-endian bytes per coefficient."""
    first_column = 0 if include_t1 else 1
    for row in verification_key_rows(public_key):
        for polynomial in row[first_column:]:
            yield _pack(inverse_ntt(polynomial), 24)


@lru_cache(maxsize=16)
def _link(public_key, artifact):
    if artifact.storage_tag == POINTWISE_TEMPLATE_TAG:
        key_operands = map(number, pointwise_columns(public_key))
    elif artifact.storage_tag == POLYNOMIAL_TEMPLATE_TAG:
        key_operands = map(push, key_polynomials(public_key))
    elif artifact.storage_tag == POLYNOMIAL_T1_TEMPLATE_TAG:
        key_operands = map(push, key_polynomials(public_key, include_t1=False))
    else:
        raise ValueError("unknown Script template artifact tag")
    operands = chain(key_operands, (push(pure_message_prefix(public_key, b"")),))
    lock = bytearray(_key_header(public_key, artifact))
    start = 0
    for offset, operand in zip(artifact.offsets, operands, strict=True):
        lock.extend(artifact.script[start:offset])
        lock.extend(operand)
        start = offset + 1
    lock.extend(artifact.script[start:])
    return bytes(lock)


def locking_script(public_key, *, template=None):
    """Fill the public key's data slots in its precompiled payment template."""
    parameters = parameters_for_key(public_key)
    return _link(public_key, _template(parameters) if template is None else template)


def recognize_lock(script, expected_key=None, *, template=None):
    """Match the full lock against the active template or a trusted explicit snapshot."""
    # Every profile encodes its tagged key with a canonical PUSHDATA2.
    if not isinstance(script, bytes) or script[:1] != b"\x4d":
        return None
    end = 3 + int.from_bytes(script[1:3], "little")
    hash_start = 3 + len(_KEY_TAG)
    key_start = hash_start + 32
    if script[3:hash_start] != _KEY_TAG or end > len(script):
        return None
    public_key = script[key_start:end]
    if expected_key is not None and expected_key != public_key:
        return None
    try:
        parameters = parameters_for_key(public_key)
    except ValueError:
        return None
    if template is None:
        template = _template(parameters)
    elif len(template.offsets) != _key_operand_count(parameters, template.storage_tag) + 1:
        return None
    template_hash = template.template_hash
    if script[hash_start:key_start].hex() != template_hash or script != _link(public_key, template):
        return None
    return {
        "template": f"pure-{parameters.name.lower()}",
        "publicKey": public_key.hex(),
        "templateSha256": template_hash,
    }


def matches_lock(script, public_key, *, template=None):
    """Match the canonical lock for the authenticated public key."""
    return script == locking_script(public_key, template=template)
