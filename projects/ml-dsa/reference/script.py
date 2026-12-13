"""Compile the ML-DSA Forth verifier or a BSV payment template offline."""

from functools import cache
from pathlib import Path

from fourthgraph.wallet.ml_dsa.fips204 import parameters_for_key, pure_message_prefix
from fourthgraph.wallet.ml_dsa.payment_template import key_polynomials, locking_script, matches_lock, pointwise_columns
from fourthgraph.compiler.script_builder import ScriptBuilder
from fourthgraph.compiler.source import evaluate

_PAYMENT_SOURCE = Path(__file__).resolve().parents[1] / "forth/payment-lock.fth"


@cache
def _compiler():
    return ScriptBuilder.from_file(_PAYMENT_SOURCE)


def _profile_id(parameters):
    return int(parameters.name.removeprefix("ML-DSA-"))


def _verifier_inputs(public_key, context, *, script_layout="tp2"):
    if not isinstance(context, bytes) or len(context) > 255:
        raise ValueError("ML-DSA context must be at most 255 bytes")
    parameters = parameters_for_key(public_key)
    if script_layout == "tp2":
        operands = b"".join(value.to_bytes(3 * parameters.rows, "big") for value in pointwise_columns(public_key))
    elif script_layout == "tp4":
        operands = b"".join(key_polynomials(public_key, include_t1=False))
    else:
        raise ValueError(f"unknown ML-DSA Script layout {script_layout!r}")
    return operands, pure_message_prefix(public_key, context), _profile_id(parameters)


def verify_message_script(public_key, message_bytes, *, context=b"", script_layout="tp2"):
    """Compile a verifier that consumes a message and signature from the stack."""
    if type(message_bytes) is not int or message_bytes < 0:
        raise ValueError("ML-DSA message length must be a nonnegative integer")
    operands, prefix, profile = _verifier_inputs(public_key, context, script_layout=script_layout)
    if script_layout == "tp4":
        return _compiler().emit("ml-dsa-verify-message-t1", b"", operands, public_key[32:], prefix,
                                message_bytes, profile)
    return _compiler().emit("ml-dsa-verify-message", b"", operands, prefix, message_bytes, profile)


def _challenge_kernels(public_key, message_bytes, context):
    operands, prefix, profile = _verifier_inputs(public_key, context)
    compiler = _compiler()
    parameters, = evaluate(compiler.words["ml-dsa-bsv-profile"], profile)
    return {
        "ml-dsa-decode-signature": compiler.emit("ml-dsa-decode-signature", b"", profile),
        "ml-dsa-sample-challenge": compiler.emit("ml-dsa-sample-challenge", b"", parameters),
        "ml-dsa-verify-equation": compiler.emit("ml-dsa-reconstruct-equation", b"", operands, parameters),
        "ml-dsa-apply-hints": compiler.emit("ml-dsa-use-hints", b"", parameters),
        "ml-dsa-hash-mu": compiler.emit("ml-dsa-hash-mu", b"", prefix, message_bytes),
        "ml-dsa-hash-challenge": compiler.emit("ml-dsa-hash-challenge", b"", parameters),
    }, prefix


def payment_binding_fragments():
    compiler = _compiler()
    return compiler.emit("ml-dsa-check-authorization", b""), compiler.emit("ml-dsa-bind-input", b"")


def compile_payment_body(public_key):
    """Compile a key-specific payment lock body for reference comparison."""
    operands, prefix, profile = _verifier_inputs(public_key, b"")
    return _compiler().emit("ml-dsa-payment-lock", b"", operands, prefix, profile)


def compile_payment_template(parameters):
    """Compile the key-independent Script containing public-key link slots."""
    return _compiler().emit(f"ml-dsa-payment-{_profile_id(parameters)}")
