"""Connect the shared wallet API to the P-384 payment template."""

from hashlib import sha256

from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import CHRONICLE
from fourthgraph.compiler.preimage import compile_preimage

from p384_payment import CURRENT_TEMPLATE, LEGACY_TEMPLATE, TEMPLATES, authorization, lock_for_commitment, lock_for_public_key
from p384_payment import owner_commitment, recognize_template, unlocking_script
from witness import forkid_constructor, reconstruction


def lock_owner(owner, profile=None):
    return lock_for_commitment(owner, template=CURRENT_TEMPLATE if profile is None else profile)


def lock(public_key, profile=None):
    return lock_for_public_key(public_key, template=CURRENT_TEMPLATE if profile is None else profile)


def recognize(script, public_key):
    matched = recognize_template(script)
    if matched is None:
        return None
    template, owner = matched
    if public_key is not None and owner_commitment(public_key, template=template) != owner:
        return None
    field = "ownerSha256" if template == LEGACY_TEMPLATE else "ownerHash160"
    return {"template": template, field: owner.hex()}


def sign_previous(tx, index, previous, public_key, signer, sighash, options):
    matched = recognize(previous.script, public_key)
    if matched is None:
        raise ValueError("selected prevout does not match the P-384 key and lock")
    auth = authorization(tx, index, previous.value, sighash)
    digest = auth.checked_digest()
    payload = sha256(auth.preimage).digest() if options.get("signMessage") else digest
    template = matched["template"]
    witness = unlocking_script(auth, public_key, signer(payload), template=template)
    if options.get("chronicleActive") is True:
        tail = witness[len(push(auth.preimage)):]
        if sighash & CHRONICLE and options.get("compressOtda", template == CURRENT_TEMPLATE):
            versions = TEMPLATES if template == CURRENT_TEMPLATE else (template,)
            patterns = tuple(reconstruction(version) for version in versions)
            plan = compile_preimage(tx, index, auth, patterns, chronicle_active=True, witness_tail_bytes=len(tail))
            witness = plan.program + tail
        elif template == CURRENT_TEMPLATE and sighash == 0x41:
            witness = forkid_constructor(tx, index, auth) + tail
    return tx.with_script(index, witness)
