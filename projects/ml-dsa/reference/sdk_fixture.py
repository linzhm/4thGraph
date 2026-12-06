import os

from fourthgraph.wallet.ml_dsa.fips204 import PARAMETER_SETS
from mldsa import test_only_vector
from fourthgraph.wallet.ml_dsa.payment_template import locking_script


def cases():
    openssl = os.environ.get("ML_DSA_OPENSSL", "openssl")
    for parameters in PARAMETER_SETS:
        for seed_byte, sighash in ((3, 0x41), (4, 0xe1)):
            yield _case(bytes((seed_byte,)) * 32, sighash, openssl, parameters)


def _case(seed, sighash, openssl, parameters):
    public, _ = test_only_vector(seed, bytes(32), openssl=openssl, parameters=parameters)

    def signer(message):
        derived, signature = test_only_vector(seed, message, openssl=openssl, parameters=parameters)
        assert public == derived
        return signature

    profile = f"pure-{parameters.name.lower()}"
    case = dict(public_key=public, signer=signer, profile=profile, sighash=sighash, algorithm=profile)
    if sighash == 0xe1:
        case.update(destination=locking_script(public), reconstructed=True)
    return case
