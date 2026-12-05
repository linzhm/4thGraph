"""Pure ML-DSA Script verifier and BSV payment binding."""

from hashlib import shake_256
from pathlib import Path

from challenge_script import sample_in_ball_script
from fips204 import ML_DSA_44, parameters_for_key
from hint_script import apply_hints_with_packed_nibbles_script, apply_hints_with_packed_rounding_script
from mldsa import DIGEST_BYTES
from ntt_script import packed_response_equation_script
from polynomial import DEGREE
from shake_script import shake256_script
from signature_script import signature_decode_script
from fourthgraph.bsv.pushtx import authorization_checks, check_binding
from fourthgraph.bsv.script import asm
from fourthgraph.compiler.lowering import compile_word
from fourthgraph.compiler.script_builder import ScriptBuilder, build_word
from fourthgraph.compiler.source import SourceCompiler
from fourthgraph.compiler.wordsets import Primitive

# Domain-separate the current ML-DSA payment lock through its scriptCode.
_TAG = asm("OP_1 OP_DROP OP_NOP")
ORDINARY_CODE = _TAG + asm("OP_ENDIF OP_CHECKSIG")
COMPANION_CODE = _TAG + asm("OP_IF OP_CHECKSIGVERIFY OP_ELSE OP_CODESEPARATOR") + ORDINARY_CODE
_FORTH = Path(__file__).resolve().parents[1] / "forth"
_PAYMENT_SOURCE = _FORTH / "payment-lock.fth"
_CHALLENGE_SOURCE = _FORTH / "challenge.fth"
_SHAKE_OPTIONS = {
    "compact": True,
    "optimize": True,
    "packed_rows": True,
    "packed_state": True,
    "stream_rows": True,
    "vector_bytes": True,
    "direct_absorb": True,
}


def verify_message_script(public_key, message_bytes, *, context=b""):
    """Compile a verifier that consumes the message and signature from the stack."""
    return _challenge_builder(public_key, message_bytes, context).emit("ml-dsa-verify-message", b"")


def _challenge_kernels(public_key, message_bytes, context):
    parameters = parameters_for_key(public_key)
    if not isinstance(context, bytes) or len(context) > 255:
        raise ValueError("ML-DSA context must be at most 255 bytes")
    if type(message_bytes) is not int or message_bytes < 0:
        raise ValueError("ML-DSA message length must be a nonnegative integer")

    prefix = shake_256(public_key).digest(64) + bytes((0, len(context))) + context
    high_bits_bytes = parameters.rows * DEGREE * parameters.high_bits // 8
    hints = (apply_hints_with_packed_rounding_script() if parameters == ML_DSA_44
             else apply_hints_with_packed_nibbles_script(parameters))
    kernels = {
        "ml-dsa-decode-signature": signature_decode_script(
            compact=True, signed_response=True, sparse_hints=True, packed_response=True, parameters=parameters,
        ),
        "ml-dsa-sample-challenge": sample_in_ball_script(
            **_SHAKE_OPTIONS, signed=True, search=True, find_by_borrow=True, parameters=parameters,
        ),
        "ml-dsa-verify-equation": packed_response_equation_script(public_key, compact_packing=True),
        "ml-dsa-apply-hints": hints,
        "ml-dsa-hash-mu": shake256_script(len(prefix) + message_bytes, 64, **_SHAKE_OPTIONS),
        "ml-dsa-hash-challenge": shake256_script(64 + high_bits_bytes, parameters.challenge_bytes, **_SHAKE_OPTIONS),
    }
    return kernels, prefix


def _challenge_builder(public_key, message_bytes, context=b""):
    kernels, prefix = _challenge_kernels(public_key, message_bytes, context)
    vocabulary = {
        name: build_word("script", "script", lambda code, kernel=kernel: code + kernel)
        for name, kernel in kernels.items()
    }
    vocabulary.update({
        "ml-dsa-message-bytes": build_word("", "cell", lambda: message_bytes),
        "ml-dsa-mu-prefix": build_word("", "bytes", lambda: prefix),
    })
    return ScriptBuilder.from_file(_CHALLENGE_SOURCE, vocabulary=vocabulary)


def _runtime_fragment(takes, gives, code):
    def run(*_):
        raise ValueError("this fragment must run in a Bitcoin Script interpreter")

    return Primitive(tuple(takes.split()), tuple(gives.split()), code, run, "Script runtime", may_fail=True)


def locking_script(public_key):
    """Compile the current payment lock for the public key's parameter set."""
    challenges = _challenge_builder(public_key, DIGEST_BYTES).emit("ml-dsa-challenge", b"")
    vocabulary = {
        "check-authorization": _runtime_fragment(
            "bytes bytes bytes", "bytes bytes", authorization_checks(ORDINARY_CODE, COMPANION_CODE)),
        "reconstruct-challenge": _runtime_fragment("bytes bytes", "bytes bytes", challenges),
        "bind-input": _runtime_fragment("bytes", "cell", check_binding(COMPANION_CODE, compact=True)),
    }
    frontend = SourceCompiler(_PAYMENT_SOURCE.read_text(encoding="ascii"), vocabulary=vocabulary,
                              source_path=_PAYMENT_SOURCE)
    return compile_word(frontend.words["ml-dsa-payment-lock"], "stack", spend_entry=True).script


def matches_lock(script, public_key):
    """Match the canonical payment lock for the expected public key."""
    return script == locking_script(public_key)
