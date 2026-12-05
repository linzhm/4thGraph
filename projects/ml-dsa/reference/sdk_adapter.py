"""Pure ML-DSA payment authorization for an external empty-context signer."""
from fips204 import parameters_for_key
from payment import sign_previous as authorize_previous
from payment import sign_spend as authorize
from script import locking_script, matches_lock


def signing_algorithm(public_key):
    return f"pure-{parameters_for_key(public_key).name.lower()}"


def lock(public_key, profile):
    if profile is not None and profile != signing_algorithm(public_key):
        raise ValueError("ML-DSA payment profile does not match the public key")
    return locking_script(public_key)


def recognize(script, public_key):
    if public_key is None:
        raise ValueError("ML-DSA recognition requires the expected public key")
    if matches_lock(script, public_key):
        return {"template": signing_algorithm(public_key)}
    return None


def sign_spend(tx, index, funding_raw, public_key, signer, sighash, options):
    return authorize(tx, index, funding_raw, public_key, signer, sighash=sighash,
                     compress_otda=options.get("compressOtda", True))


def sign_previous(tx, index, previous, public_key, signer, sighash, options):
    return authorize_previous(tx, index, previous, public_key, signer, sighash=sighash,
                              compress_otda=options.get("compressOtda", True))
