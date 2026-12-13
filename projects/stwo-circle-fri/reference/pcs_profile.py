"""The one-tree, four-column Stwo PCS transcript and affine query quotient."""

from dataclasses import dataclass

from circle_profile import (CIRCLE_LOG, HASH_BYTES, P, challenge, digest, draw, half_odds_point,
                            hash_bytes, le, native_path, native_qm_bytes, qm_bytes, witness_packet)

PCS_PROFILE = "stwo-2.3.0-blake2s-circle-pcs-log2-v1"
PCS_COLUMNS = 4
PCS_OPENING_BYTES = 4 * PCS_COLUMNS + CIRCLE_LOG * HASH_BYTES
POW_NONCE = 0
CONFIG = {
    "fri_config": {"fold_step": 1, "log_blowup_factor": 1, "log_last_layer_degree_bound": 0, "n_queries": 1},
    "lifting_log_size": None,
    "pow_bits": 0,
}
STATEMENT_FIELDS = {"profile", "pcs_root", "sampled_values", "circle_root", "line_root", "final_constant"}
ONE = (1, 0, 0, 0)
ZERO = (0, 0, 0, 0)


def add(left, right):
    return tuple((a + b) % P for a, b in zip(left, right, strict=True))


def sub(left, right):
    return tuple((a - b) % P for a, b in zip(left, right, strict=True))


def scale(value, factor):
    return tuple(limb * factor % P for limb in value)


def cm_mul(left, right):
    a, b = left
    c, d = right
    return ((a * c - b * d) % P, (a * d + b * c) % P)


def cm_inverse(value):
    a, b = value
    norm = pow((a * a + b * b) % P, -1, P)
    return (a * norm % P, -b * norm % P)


def qm_mul(left, right):
    a, b = left[:2], left[2:]
    c, d = right[:2], right[2:]
    return (*add(cm_mul(a, c), cm_mul((2, 1), cm_mul(b, d))),
            *add(cm_mul(a, d), cm_mul(b, c)))


def qm_inverse(value):
    a, b = value[:2], value[2:]
    norm = cm_inverse(sub(cm_mul(a, a), cm_mul((2, 1), cm_mul(b, b))))
    return (*cm_mul(a, norm), *scale(cm_mul(b, norm), -1))


def conjugate(value):
    # Stwo's QM31 complex conjugate fixes CM31 and sends u to -u.
    return (*value[:2], *scale(value[2:], -1))


def sampled_point(root_digest):
    t = challenge(root_digest)
    squared = qm_mul(t, t)
    inverse = qm_inverse(add(ONE, squared))
    return qm_mul(sub(ONE, squared), inverse), qm_mul(scale(t, 2), inverse)


@dataclass(frozen=True)
class Transcript:
    config_digest: bytes
    root_digest: bytes
    prefix_digest: bytes
    query_digest: bytes
    sample_point: tuple
    quotient_alpha: tuple
    circle_alpha: tuple
    line_alpha: tuple
    query: int

    def quotient(self, samples):
        """Return constants for Stwo's Q(row) = offset + sum(weights[i]*row[i])."""
        sample_x, sample_y = self.sample_point
        c = sub(conjugate(sample_y), sample_y)
        if c == ZERO:
            raise ValueError("Stwo requires distinct y coordinates for the sample and its conjugate")
        x, y = half_odds_point(self.query & ~1, CIRCLE_LOG)
        y = -y % P if self.query & 1 else y
        denominator = sub(cm_mul(sub(sample_x[:2], (x, 0)), sample_y[2:]),
                          cm_mul(sub(sample_y[:2], (y, 0)), sample_x[2:]))
        inverse = (*cm_inverse(denominator), 0, 0)
        offset = ZERO
        power = ONE
        weights = []
        for value in samples:
            a = sub(conjugate(value), value)
            b = sub(qm_mul(value, c), qm_mul(a, sample_y))
            coefficient = qm_mul(power, inverse)
            weights.append(qm_mul(coefficient, c))
            offset = sub(offset, qm_mul(coefficient, add(scale(a, y), b)))
            power = qm_mul(power, self.quotient_alpha)
        return tuple(weights), offset


@dataclass(frozen=True)
class PcsStatement:
    pcs_root: bytes
    sampled_values: tuple
    circle_root: bytes
    line_root: bytes
    final_constant: bytes

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict) or raw.keys() != STATEMENT_FIELDS or raw["profile"] != PCS_PROFILE:
            raise ValueError(f"expected a complete {PCS_PROFILE} statement")
        samples = raw["sampled_values"]
        if not isinstance(samples, list) or len(samples) != PCS_COLUMNS:
            raise ValueError("expected one QM31 sample per PCS column")
        return cls(hash_bytes(raw["pcs_root"]), tuple(map(qm_bytes, samples)),
                   hash_bytes(raw["circle_root"]), hash_bytes(raw["line_root"]), qm_bytes(raw["final_constant"]))

    def sample_limbs(self):
        return tuple(tuple(int.from_bytes(sample[i:i + 4], "little") for i in range(0, len(sample), 4))
                     for sample in self.sampled_values)

    def transcript(self):
        config_digest = initial_config_digest()
        root_digest = digest(config_digest + self.pcs_root)
        return opening_transcript(config_digest, root_digest, self.sampled_values, self)


def initial_config_digest():
    fri = CONFIG["fri_config"]
    words = (CONFIG["pow_bits"], fri["log_blowup_factor"], fri["n_queries"],
             fri["log_last_layer_degree_bound"], fri["fold_step"], CONFIG["lifting_log_size"] or 0, 0, 0)
    return digest(bytes(HASH_BYTES) + b"".join(map(le, words)))


def opening_transcript(config_digest, root_digest, sampled_values, statement):
    prefix_digest = digest(root_digest + b"".join(sampled_values))
    circle_digest = digest(prefix_digest + statement.circle_root)
    line_digest = digest(circle_digest + statement.line_root)
    final_digest = digest(line_digest + statement.final_constant)
    query_digest = digest(final_digest + POW_NONCE.to_bytes(8, "little"))
    query = draw(query_digest, 0)[0] & ((1 << CIRCLE_LOG) - 1)
    return Transcript(config_digest, root_digest, prefix_digest, query_digest, sampled_point(root_digest),
                      challenge(prefix_digest), challenge(circle_digest), challenge(line_digest), query)


def pcs_packet(proof, statement):
    [commitment] = proof["commitments"]
    [samples] = proof["sampled_values"]
    [decommitment] = proof["decommitments"]
    [columns] = proof["queried_values"]
    if (proof["config"] != CONFIG or type(proof["proof_of_work"]) is not int or proof["proof_of_work"] != POW_NONCE
            or bytes(commitment) != statement.pcs_root or len(samples) != PCS_COLUMNS or len(columns) != PCS_COLUMNS
            or tuple(native_qm_bytes(value) for [value] in samples) != statement.sampled_values):
        raise ValueError("native PCS proof differs from the public statement or fixed configuration")
    row = qm_bytes([value for [value] in columns])
    return witness_packet(proof["fri_proof"], statement) + row + native_path(decommitment, CIRCLE_LOG)
