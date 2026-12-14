"""Host witness for one v11 owner TRANSFER. No proof or signature generation."""
from dataclasses import dataclass

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils

from check_claim_continuation import transfer_endpoint, transfer_source
from namespace_project.direct_fixed_lease import (
    OPERATIONS, SIGHASH, artifacts, lease_state, prepare_lease, script, tx,
)
from offline_path_terminal import FEES


@dataclass(frozen=True)
class OwnerStep:
    prior: bytes
    successor: bytes
    input_index: int
    outpoint: bytes
    preimage: bytes
    compressed_key: bytes
    signature_der: bytes

    @property
    def digest(self):
        return tx.hash256(self.preimage)

    @property
    def scalars(self):
        return utils.decode_dss_signature(self.signature_der)


def pushes(witness):
    ops = list(artifacts.script_listing(witness))
    if len(ops) != 3 or any(op["op"] != "PUSH" for op in ops):
        raise ValueError("expected sponsor, intent and ForkID image")
    values = tuple(bytes.fromhex(op["data_hex"]) for op in ops)
    if b"".join(map(script.push, values)) != witness:
        raise ValueError("noncanonical owner witness")
    return values


def owner_step(prior, settled, moved, funding, policy, approved_root, *, index=0):
    """Require an externally authenticated prior. Check the archived synthetic sponsor policy."""
    if index != 0 or len(moved.inputs) != 2 or not moved.outputs:
        raise ValueError("wrong Lease input layout")
    old = transfer_source(prior, settled, moved, policy, approved_root)
    sponsor, intent, image = pushes(moved.inputs[index].script)
    if (sponsor != moved.inputs[1].outpoint() or len(intent) < 99
            or intent[0] != OPERATIONS["transfer"] or intent[-1] != SIGHASH):
        raise ValueError("wrong TRANSFER witness")
    key, der = intent[57:90], intent[90:-1]
    new = lease_state(policy, moved.outputs[0])
    # Reuse the actual constructor's HASH160, owner change, term and payment checks.
    prepared = prepare_lease(
        policy, settled.serialize(), funding.serialize(), 0, action="transfer",
        owner=new.owner, zone=new.zone, credits=new.credits, owner_public_key=key, **FEES)
    if (prepared.transaction != moved.with_script(index, b"")
            or intent[1:57] != moved.outputs[0].script[35:91]):
        raise ValueError("different authorized successor or funding")
    expected = tx.preimage_forkid(moved, index, old.value, policy.lease_code, SIGHASH)
    if image != expected or tx.hash256(image) != prepared.owner_digest:
        raise ValueError("different ForkID preimage")
    # Prehashed avoids re-hashing the double-SHA256 ForkID digest a third time.
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256K1(), key).verify(
        der, prepared.owner_digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
    # Contract replay independently executes CHECKSIG and all successor assertions.
    endpoint = transfer_endpoint(prior, settled, moved, policy, approved_root)
    return OwnerStep(prior, endpoint, index, moved.inputs[index].outpoint(), image, key, der)
