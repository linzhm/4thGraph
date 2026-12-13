"""Pure ML-DSA benchmark fixtures with the independent OpenSSL signer."""
from functools import partial
import os

if __package__:
    from .mldsa import DIGEST_BYTES, test_only_vector
else:
    from mldsa import DIGEST_BYTES, test_only_vector

from fourthgraph.wallet.ml_dsa.fips204 import ML_DSA_44, PARAMETER_SETS
from fourthgraph.wallet.ml_dsa.payment import sign_spend
from fourthgraph.wallet.ml_dsa.payment_template import locking_script, read_payment_template
from fourthgraph.benchmark.cases import Coin, Template, seed
from fourthgraph.bsv.transaction import Output


def coin(label, value, *, parameters=ML_DSA_44, compress_otda=True, template=None):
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
            template=template,
        )

    return Coin(Output(value, locking_script(public, template=template)), unlock)


TEMPLATES = {
    f"pure-{parameters.name.lower()}": Template(partial(coin, parameters=parameters))
    for parameters in PARAMETER_SETS
}


def comparison_templates(bundle, options):
    """Use the same deterministic signer with a selected compiled template snapshot."""
    if bundle is None:
        raise ValueError("ML-DSA spend comparisons require a compiled payment template bundle")
    compress_otda = options.get("compress_otda", True)
    if options.keys() - {"compress_otda"} or type(compress_otda) is not bool:
        raise ValueError("ML-DSA spend comparison options accept only a Boolean compress_otda")
    artifacts = {}
    for parameters in PARAMETER_SETS:
        path = bundle / f"{parameters.name.lower()}.zlib"
        try:
            artifacts[parameters] = read_payment_template(parameters, path)
        except OSError as error:
            raise ValueError(f"cannot read the compiled {parameters.name} template from {bundle}") from error
    return {
        f"pure-{parameters.name.lower()}": Template(partial(
            coin, parameters=parameters, compress_otda=compress_otda, template=artifacts[parameters],
        ))
        for parameters in PARAMETER_SETS
    }


def components(_samples):
    from script import _challenge_kernels, payment_binding_fragments
    from test_payment import TEST_SEED

    openssl = os.environ.get("ML_DSA_OPENSSL", "openssl")
    authorization_bytes, binding_bytes = map(len, payment_binding_fragments())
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
