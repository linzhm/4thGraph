"""Transparent recursion input adapter. No approved AIR or verifier."""
PROFILE = dict(id="yns-v11-stark-fri-1", encoding="191-u8", verifier_sha256=None,
               air_sha256=None, preprocessing_commitment=None, recursion_config_sha256=None,
               required=["approved BASE guest and continuation AIR", "preprocessed columns and trace domains",
                         "field, extension, transcript domain, MMCS and FRI parameters",
                         "complete constraint, opening and FRI checks in Script"])


def inputs(public):
    return list(public)


def decode(values):
    if len(values) != 191 or any(type(x) is not int or not 0 <= x < 256 for x in values):
        raise ValueError("expected 191 canonical byte values")
    return bytes(values)
