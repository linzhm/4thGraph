"""Pure ML-DSA benchmark fixtures with the independent OpenSSL signer."""
from functools import partial
import os

from fips204 import ML_DSA_44, PARAMETER_SETS
from mldsa import DIGEST_BYTES, test_only_vector
from payment import sign_spend
from payment_template import locking_script
from fourthgraph.benchmark.cases import Coin, Template, seed
from fourthgraph.bsv.pushtx import check_binding
from fourthgraph.bsv.transaction import Output


def coin(label, value, *, parameters=ML_DSA_44, compress_otda=True):
    private_seed = seed(label)
    openssl = os.environ.get("ML_DSA_OPENSSL", "openssl")
    public, _ = test_only_vector(private_seed, bytes(32), openssl=openssl, parameters=parameters)

    def signer(digest):
        derived, signature = test_only_vector(private_seed, digest, openssl=openssl, parameters=parameters)
        if derived != public:
            raise ValueError("OpenSSL returned a different fixture key")
        return signature

    def unlock(tx, index, parent, flag, _scratch):
        return sign_spend(
            tx, index, parent.serialize(), public, signer, sighash=flag, compress_otda=compress_otda,
        )

    return Coin(Output(value, locking_script(public)), unlock)


TEMPLATES = {
    f"pure-{parameters.name.lower()}": Template(partial(coin, parameters=parameters))
    for parameters in PARAMETER_SETS
}


def components(_samples):
    from script import COMPANION_CODE, ORDINARY_CODE, _challenge_kernels
    from test_payment import TEST_SEED
    from fourthgraph.bsv.pushtx import authorization_checks

    openssl = os.environ.get("ML_DSA_OPENSSL", "openssl")
    authorization_bytes = len(authorization_checks(ORDINARY_CODE, COMPANION_CODE))
    binding_bytes = len(check_binding(COMPANION_CODE, compact=True))
    sizes = {}
    for parameters in PARAMETER_SETS:
        key, _ = test_only_vector(TEST_SEED, bytes(DIGEST_BYTES), openssl=openssl, parameters=parameters)
        kernels, _ = _challenge_kernels(key, DIGEST_BYTES, b"")
        sizes[parameters.name] = {
            **{name.removeprefix("ml-dsa-").replace("-", "_"): len(code) for name, code in kernels.items()},
            "authorization": authorization_bytes,
            "input_binding": binding_bytes,
            "payment_lock": len(locking_script(key)),
        }
    return {"payment_script_bytes": sizes}
