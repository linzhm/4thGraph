"""OpenSSL-backed reference for pure FIPS 204 ML-DSA."""

from pathlib import Path
import subprocess
import tempfile

from fourthgraph.wallet.ml_dsa.fips204 import ML_DSA_44, PARAMETER_SETS, parameters_for_key, verify

DIGEST_BYTES = 32

def _public_key_der_prefix(parameters):
    # SubjectPublicKeyInfo for id-ml-dsa-*. The algorithm takes no parameters.
    algorithm = bytes.fromhex("300b06096086480165030403") + bytes((parameters.oid_suffix,))
    bit_string_size = parameters.public_key_bytes + 1  # zero unused bits byte
    bit_string = b"\x03\x82" + bit_string_size.to_bytes(2, "big") + b"\x00"
    size = len(algorithm) + len(bit_string) + parameters.public_key_bytes
    return b"\x30\x82" + size.to_bytes(2, "big") + algorithm + bit_string


def _check_message(message, context):
    if not isinstance(message, bytes) or not isinstance(context, bytes):
        raise TypeError("message and context must be bytes")
    if len(context) > 255:
        raise ValueError("ML-DSA context exceeds 255 bytes")


def _message_input(message, context):
    # OpenSSL 3.5 pkeyutl's one-shot path cannot read a zero-byte file.
    # Supply the exact Pure ML-DSA encoding and skip the CLI's framing in this case.
    if not message:
        return bytes((0, len(context))) + context, ["-pkeyopt", "message-encoding:0"]
    parameters = ["-pkeyopt", "message-encoding:1"]
    if context:
        parameters.extend(("-pkeyopt", f"hexcontext-string:{context.hex()}"))
    return message, parameters


def _openssl(executable, arguments):
    return subprocess.run([executable, *arguments], capture_output=True, timeout=30)


def verify_openssl(public_key, message, signature, *, context=b"", openssl="openssl"):
    """Verify raw public key and signature bytes using Pure ML-DSA."""
    _check_message(message, context)
    try:
        parameters = parameters_for_key(public_key)
    except ValueError:
        return False
    if not isinstance(signature, bytes) or len(signature) != parameters.signature_bytes:
        return False
    input_bytes, options = _message_input(message, context)

    with tempfile.TemporaryDirectory(prefix="ml-dsa-verify-") as directory:
        public_file = Path(directory, "public.der")
        message_file = Path(directory, "message")
        signature_file = Path(directory, "signature")
        public_file.write_bytes(_public_key_der_prefix(parameters) + public_key)
        message_file.write_bytes(input_bytes)
        signature_file.write_bytes(signature)
        result = _openssl(openssl, [
            "pkeyutl", "-verify", "-rawin", "-pubin", "-keyform", "DER",
            "-inkey", str(public_file), "-in", str(message_file),
            "-sigfile", str(signature_file), *options,
        ])
    if result.returncode == 0:
        return True
    if result.stdout.strip() == b"Signature Verification Failure":
        return False
    result.check_returncode()


def authorize_digest(public_key, digest, signer, *, context=b""):
    """Call signer(digest, context) and verify its raw signature.

    The caller must approve the transaction and derive the supplied digest.
    The callback holds the signing key and owns authorization and key policy.
    """
    _check_message(digest, context)
    if len(digest) != DIGEST_BYTES:
        raise ValueError("transaction digest must be 32 bytes")
    parameters = parameters_for_key(public_key)
    signature = signer(digest, context)
    if not verify(public_key, digest, signature, context=context):
        raise ValueError(f"invalid {parameters.name} signature from external signer")
    return signature


def test_only_vector(seed, message, *, context=b"", openssl="openssl", parameters=ML_DSA_44):
    """Generate reproducible vectors with a public seed and deterministic rnd."""
    _check_message(message, context)
    if not isinstance(seed, bytes) or len(seed) != 32:
        raise ValueError("test seed must be 32 bytes")
    if parameters not in PARAMETER_SETS:
        raise ValueError("unsupported ML-DSA parameter set")
    input_bytes, options = _message_input(message, context)
    with tempfile.TemporaryDirectory(prefix="ml-dsa-vector-") as directory:
        private_file = Path(directory, "test-only-private.der")
        message_file = Path(directory, "message")
        key_result = _openssl(openssl, [
            "genpkey", "-algorithm", parameters.name, "-outform", "DER",
            "-pkeyopt", f"hexseed:{seed.hex()}",
        ])
        key_result.check_returncode()
        private_file.write_bytes(key_result.stdout)
        message_file.write_bytes(input_bytes)
        public_result = _openssl(openssl, [
            "pkey", "-in", str(private_file), "-inform", "DER", "-pubout", "-outform", "DER",
        ])
        public_result.check_returncode()
        public_der = public_result.stdout
        public_key = public_der.removeprefix(_public_key_der_prefix(parameters))
        if public_key == public_der or len(public_key) != parameters.public_key_bytes:
            raise ValueError(f"unexpected {parameters.name} SubjectPublicKeyInfo")
        signature_result = _openssl(openssl, [
            "pkeyutl", "-sign", "-rawin", "-keyform", "DER", "-inkey", str(private_file),
            "-in", str(message_file), "-pkeyopt", "deterministic:1", *options,
        ])
        signature_result.check_returncode()
        signature = signature_result.stdout
    if len(signature) != parameters.signature_bytes:
        raise ValueError(f"unexpected {parameters.name} signature length")
    return public_key, signature
