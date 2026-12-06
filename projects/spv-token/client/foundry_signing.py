"""SPV Token's unsigned signing request and its Foundry adapter."""

from dataclasses import dataclass

from shared.token_foundry import Adapter, AdapterPin, Operation, Phase, ordered_signing_rows
from shared.transaction import FORKID, SIGHASH_ALL, Transaction, hash256


SIGHASH = bytes([FORKID | SIGHASH_ALL])


def signing_request(name, policy_digest, transaction, authorizations, preimages):
    roles = ordered_signing_rows(
        (role, key, hash256(preimage), SIGHASH)
        for (role, key), preimage in zip(authorizations, preimages, strict=True)
    )
    return {"action": name, "policy_digest": policy_digest.hex(),
            "unsigned_transaction": transaction.serialize().hex(), "roles": roles}


@dataclass(frozen=True)
class TransferSigningMaterial:
    """Internal output of the SPV preparation path, before wallet authorization."""

    policy_digest: bytes
    transaction: Transaction
    holder: bytes
    sponsor: bytes
    preimages: tuple[bytes, bytes]


def transfer_signing_adapter(approved: AdapterPin, loaded: AdapterPin) -> Adapter:
    """Expose the signing-request stage of single-holder transfer preparation."""
    if loaded.protocol != "spv-token":
        raise ValueError("expected the SPV Token adapter pin")

    def prepare(request):
        material = request.get("material")
        if not isinstance(material, TransferSigningMaterial):
            raise ValueError("expected SPV-prepared transfer signing material")
        if material.policy_digest.hex() != loaded.profile_sha256:
            raise ValueError("prepared transfer uses a different profile")
        if len(material.transaction.inputs) != 2 or any(txin.script for txin in material.transaction.inputs):
            raise ValueError("expected an unsigned transfer with a holder and sponsor input")
        authorizations = (("holder", material.holder), ("sponsor", material.sponsor))
        return {"signing": signing_request("transfer", material.policy_digest, material.transaction,
                                           authorizations, material.preimages)}

    return Adapter(approved, loaded, {(Operation.TRANSFER, Phase.PREPARE): prepare})
