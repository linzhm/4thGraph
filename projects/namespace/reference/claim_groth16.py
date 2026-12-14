"""Direct BLS12-381 input adapter. No circuit or ceremony."""
PROFILE = dict(id="yns-v11-direct-groth16-bls381-1", encoding="le31x6+le5", verifier_sha256=None,
               r1cs_sha256=None, vk_sha256=None, phase_two_sha256=None,
               required=["complete direct relation R1CS including authorization and unique successors",
                         "circuit-specific phase two and pinned VK", "seven-input mandatory Script link"])


def inputs(public):
    return [int.from_bytes(public[i:i+31], "little") for i in range(0, len(public), 31)]


def decode(values):
    if len(values) != 7:
        raise ValueError("expected seven scalars")
    result = bytearray()
    for x, width in zip(values, [31]*6+[5], strict=True):
        if type(x) is not int or not 0 <= x < 1 << (8*width):
            raise ValueError("noncanonical public limb")
        result.extend(x.to_bytes(width, "little"))
    return bytes(result)
