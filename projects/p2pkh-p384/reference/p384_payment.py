"""Build and spend a P-384 BSV payment lock with an external DER signer."""

from argparse import ArgumentParser
from functools import cache
from hashlib import new, sha256
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils

from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.spend_authorization import DEFAULT_SIGHASH, prepare_authorization
from fourthgraph.bsv.transaction import Input, Transaction, amount
from fourthgraph.compiler.script_builder import ScriptBuilder

CURVE = ec.SECP384R1()
FIELD = 2**384 - 2**128 - 2**96 + 2**32 - 1
ORDER = int('ffffffffffffffffffffffffffffffffffffffffffffffffc7634d81f4372ddf581a0db248b0a77aecec196accc52973', 16)
B = int('b3312fa7e23ee7e4988e056be3f82d19181d9c6efe8141120314088f5013875ac656398d8a2ed19d2a85c8edd3ec2aef', 16)
SCALAR_BYTES = 48
PUBLIC_KEY_BYTES = 1 + 2 * SCALAR_BYTES
LEGACY_TEMPLATE = 'v0.1.0'
HASH160_TEMPLATE = 'v0.2.0'
CURRENT_TEMPLATE = 'v0.3.0'
FORTH = Path(__file__).resolve().parents[1] / 'forth'
TEMPLATES = {
    CURRENT_TEMPLATE: ('payment-lock-inverse.fth', 'owner-hash160', 20),
    HASH160_TEMPLATE: ('payment-lock.fth', 'owner-hash160', 20),
    LEGACY_TEMPLATE: ('payment-lock-sha256.fth', 'owner-sha256', 32),
}
ORDINARY_CODE = asm('OP_NOP OP_NOP OP_ENDIF OP_CHECKSIG')
COMPANION_CODE = asm('OP_IF OP_NOP OP_NOP OP_CHECKSIGVERIFY OP_ELSE OP_CODESEPARATOR') + ORDINARY_CODE


@cache
def _lock_template(template):
    source, parameter, width = TEMPLATES[template]
    marker = bytes(range(0x80, 0x80 + width))
    compiler = ScriptBuilder.from_file(FORTH / source, bindings={parameter: marker}, optimize=template == CURRENT_TEMPLATE)
    script = compiler.emit('payment-lock')
    prefix, owner_push, suffix = script.partition(push(marker))
    if not owner_push or push(marker) in suffix:
        raise ValueError('P-384 lock must contain exactly one owner push')
    return prefix + owner_push[:1], suffix


def _public_key(encoded):
    if not isinstance(encoded, bytes) or len(encoded) != PUBLIC_KEY_BYTES or encoded[0] != 4:
        raise ValueError('expected a 97-byte uncompressed P-384 public key')
    return ec.EllipticCurvePublicKey.from_encoded_point(CURVE, encoded)


def owner_commitment(public_key, *, template=CURRENT_TEMPLATE):
    """Hash a canonical SEC 1 public key using the selected template."""
    if template not in TEMPLATES:
        raise ValueError('unsupported P-384 lock template')
    _public_key(public_key)
    digest = sha256(public_key).digest()
    return digest if template == LEGACY_TEMPLATE else new('ripemd160', digest).digest()


def lock_for_commitment(commitment, *, template=CURRENT_TEMPLATE):
    """Create a lock without asking the recipient to disclose the public key."""
    if template not in TEMPLATES:
        raise ValueError('unsupported P-384 lock template')
    width = TEMPLATES[template][2]
    if not isinstance(commitment, bytes) or len(commitment) != width:
        raise ValueError(f'expected a {width}-byte owner commitment')
    prefix, suffix = _lock_template(template)
    return prefix + commitment + suffix


def lock_for_public_key(public_key, *, template=CURRENT_TEMPLATE):
    return lock_for_commitment(owner_commitment(public_key, template=template), template=template)


def recognize_template(lock):
    """Return the version and owner commitment for an exact P-384 template."""
    for template, (_, _, width) in TEMPLATES.items():
        prefix, suffix = _lock_template(template)
        end = len(prefix) + width
        if len(lock) == end + len(suffix) and lock.startswith(prefix) and lock[end:] == suffix:
            return template, lock[len(prefix):end]
    return None


def recognize(lock):
    """Return the commitment only for a canonical P-384 payment template."""
    matched = recognize_template(lock)
    return None if matched is None else matched[1]


def authorization(tx, index, previous_amount, sighash=DEFAULT_SIGHASH):
    return prepare_authorization(tx, index, previous_amount, sighash,
                                 ordinary_code=ORDINARY_CODE, companion_code=COMPANION_CODE)


def unlocking_script(auth, public_key, signature_der, *, template=CURRENT_TEMPLATE):
    """Check an external DER signature, then encode the canonical witness."""
    if template not in TEMPLATES:
        raise ValueError('unsupported P-384 lock template')
    key = _public_key(public_key)
    digest = auth.checked_digest()
    r, s = utils.decode_dss_signature(signature_der)
    if not 0 < r < ORDER or not 0 < s < ORDER:
        raise ValueError('P-384 signature scalars must be in [1,n)')
    try:
        key.verify(signature_der, digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
    except InvalidSignature as error:
        raise ValueError('invalid P-384 signature from external signer') from error
    inverse = pow(s, -1, ORDER)
    payload = public_key + r.to_bytes(SCALAR_BYTES, 'big')
    if template == CURRENT_TEMPLATE:
        inverse = min(inverse, ORDER - inverse)
    else:
        payload += s.to_bytes(SCALAR_BYTES, 'big')
    return auth.witness(payload + inverse.to_bytes(SCALAR_BYTES, 'little'))


def sign_spend(tx, index, funding_raw, public_key, signer, *, sighash=DEFAULT_SIGHASH):
    """Bind an external signer(digest32) -> DER to a prepared BSV input."""
    if type(index) is not int or not 0 <= index < len(tx.inputs):
        raise ValueError('input index out of range')
    if not tx.outputs:
        raise ValueError('payment requires outputs')
    current = tx.inputs[index]
    if current.script:
        raise ValueError('current input already has an unlocking script')
    funding = Transaction.parse(funding_raw)
    if current.txid != funding.txid_wire() or not 0 <= current.vout < len(funding.outputs):
        raise ValueError('funding outpoint mismatch')
    previous = funding.outputs[current.vout]
    matched = recognize_template(previous.script)
    if matched is None or matched[1] != owner_commitment(public_key, template=matched[0]):
        raise ValueError('funding output does not match the P-384 key and lock')
    tx.serialize()
    auth = authorization(tx, index, previous.value, sighash)
    signature = signer(auth.checked_digest())
    return tx.with_script(index, unlocking_script(auth, public_key, signature, template=matched[0]))


def sign_payment(funding_raw, vout, outputs, fee, public_key, signer):
    """Build a balanced single-input payment with the default ForkID ALL."""
    funding = Transaction.parse(funding_raw)
    if type(vout) is not int or not 0 <= vout < len(funding.outputs):
        raise ValueError('invalid funding output')
    amount(fee)
    outputs = tuple(outputs)
    if not outputs or sum(output.value for output in outputs) + fee != funding.outputs[vout].value:
        raise ValueError('payment outputs plus fee must equal the funding value')
    tx = Transaction((Input(funding.txid_wire(), vout),), outputs)
    return sign_spend(tx, 0, funding_raw, public_key, signer)


def main():
    parser = ArgumentParser(description='Print a P-384 BSV payment lock as hex.')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--commitment', type=bytes.fromhex)
    source.add_argument('--public-key', type=bytes.fromhex)
    parser.add_argument('--template', choices=TEMPLATES, default=CURRENT_TEMPLATE)
    args = parser.parse_args()
    lock = (lock_for_commitment(args.commitment, template=args.template) if args.commitment is not None
            else lock_for_public_key(args.public_key, template=args.template))
    print(lock.hex())


if __name__ == '__main__':
    main()
