"""Public deterministic keys and signers for regtest fixtures only."""
from hashlib import new, sha256
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from .auction import SIGHASH
from .lease import SIGHASH_ALL, OPERATIONS

SECP256K1_ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141

def sign_digest(private, digest):
    """Sign only public regtest fixture data; returns DER and ForkID ALL."""
    encoded = private.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256()), deterministic_signing=True))
    r, s = utils.decode_dss_signature(encoded)
    return utils.encode_dss_signature(r, min(s, SECP256K1_ORDER - s)) + b"\x41"


def funding_witness(signer, digest, sighash, push):
    signature = signer.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256()), deterministic_signing=True))
    r, s = utils.decode_dss_signature(signature)
    der = utils.encode_dss_signature(r, min(s, SECP256K1_ORDER - s))
    return push(der + bytes([sighash]))

def _key(scalar):
    signer = ec.derive_private_key(scalar, ec.SECP256K1())
    public = signer.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint,
    )
    return signer, public, new("ripemd160", sha256(public).digest()).digest()


def sign_pair_fixture(self, candidate, covenant_parents, *, next_state=None, funding=None, signer=None):
    """Build contract witnesses and, only on BID, sign the external funding input."""
    count = len(covenant_parents)
    if funding is None:
        if signer is not None or next_state is not None or len(candidate.inputs) != count:
            raise ValueError("settlement witnesses require covenant inputs only")
        funding_outpoint = b""
        next_fields = self.lease_code or b""
    else:
        if signer is None or next_state is None or len(candidate.inputs) != count + 1:
            raise ValueError("BID witnesses require a candidate state and funding signer")
        funding_outpoint = candidate.inputs[count].outpoint()
        next_fields = next_state.next_fields()
    signed = candidate
    preimages = []
    for index, parent in enumerate(covenant_parents):
        actual = candidate.inputs[index]
        if actual.txid != parent.txid_wire():
            raise ValueError("covenant input does not match supplied parent")
        amount = parent.outputs[actual.vout].value
        preimage = self.tx.preimage_forkid(candidate, index, amount, self.code, SIGHASH)
        witness = b"".join(self.script.push(value) for value in (funding_outpoint, next_fields, preimage))
        signed = signed.with_script(index, witness)
        preimages.append(preimage)
    if funding is not None:
        actual = candidate.inputs[count]
        if actual.txid != funding.txid_wire():
            raise ValueError("funding input does not match supplied parent")
        output = funding.outputs[actual.vout]
        preimage = self.tx.preimage_forkid(candidate, count, output.value, output.script, SIGHASH)
        witness = funding_witness(signer, self.tx.hash256(preimage), SIGHASH, self.script.push)
        signed = signed.with_script(count, witness)
    return signed, tuple(preimages)


def lease_witness(self, candidate, previous, action, new, signature, public_key, *, change=None):
    actual = candidate.inputs[0]
    if actual.txid != previous.txid_wire() or actual.vout != 0:
        raise ValueError("candidate does not spend the actual Lease")
    old = self.state(previous.outputs[0])
    self.check_transition(action, old, new)
    if not signature.endswith(b"\x41") or len(public_key) != 33:
        raise ValueError("expected an ALL|FORKID signature and compressed controller key")
    payload = b"" if change is None else change[0].to_bytes(8, "little") + change[1]
    image = self.tx.preimage_forkid(candidate, 0, self.amount, self.code, SIGHASH_ALL)
    fields = (candidate.inputs[1].outpoint(), bytes([OPERATIONS[action]]) + new.encode()[32:],
              payload, signature, public_key, image)
    return b"".join(self.script.push(value) for value in fields)
