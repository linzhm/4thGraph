"""Experimental STARK wrapper input and capacity screen only. No KZG verifier."""
from claim_groth16 import inputs, decode  # Only the canonical scalar encoding is shared.
from claim_stark import PROFILE as INNER

PROFILE = dict(id="yns-v11-stark-plonk-kzg-bls381-1", encoding="le31x6+le5", verifier_sha256=None,
               inner_profile=INNER["id"], wrapper_constraints=None, wrapper_rows=None, max_degree=None,
               srs_sha256=None, srs_candidate_log2=25, vk_sha256=None,
               required=["approved inner AIR, preprocessing and recursion verifier",
                         "measured wrapper rows, blinding, quotient splitting and maximum commitment degree",
                         "verified SRS provenance, encoding, basis, generators and G2 powers",
                         "independent PLONK transcript, identities and KZG openings in Script"])


def capacity(rows, degree):
    """Necessary screen only. Rows must already include padding and reserved rows."""
    if rows is None or degree is None:
        return "unknown"
    if type(rows) is not int or type(degree) is not int or rows <= 0 or degree < 0:
        raise ValueError("invalid wrapper dimensions")
    limit = 1 << PROFILE["srs_candidate_log2"]
    if rows > limit or degree >= limit:
        return "outside conservative 2^25 powers budget"
    return "within arithmetic bound only"
