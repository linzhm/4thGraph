"""Public inputs and the native proof projection for the fixed Stwo square AIR."""

from dataclasses import dataclass
from itertools import chain

from circle_profile import (CIRCLE_LOG, HASH_BYTES, P, PACKET_BYTES, challenge, digest, hash_bytes,
                            le, native_path, native_qm_bytes, qm_bytes, witness_packet)
from pcs_profile import (CONFIG, ONE, POW_NONCE, ZERO, Transcript, add, initial_config_digest,
                         opening_transcript, qm_inverse, qm_mul, scale, sub)

AIR_PROFILE = "stwo-2.3.0-blake2s-circle-square-air-log2-v1"
TRACE_COLUMNS = 2
COMPOSITION_COLUMNS = 8
COLUMN_COUNTS = (TRACE_COLUMNS, COMPOSITION_COLUMNS)
ROW_BYTES = tuple(4 * count for count in COLUMN_COUNTS)
PATH_BYTES = CIRCLE_LOG * HASH_BYTES
AIR_PACKET_BYTES = PACKET_BYTES + sum(ROW_BYTES) + len(COLUMN_COUNTS) * PATH_BYTES
EMPTY_ROOT = digest(b"")
STATEMENT_FIELDS = {"profile", "offset", "trace_root", "composition_root", "samples",
                    "circle_root", "line_root", "final_constant"}
BASIS = (ONE, (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1))


def limbs(raw):
    return tuple(int.from_bytes(raw[i:i + 4], "little") for i in range(0, len(raw), 4))


def from_partial_evals(evals):
    result = ZERO
    for value, basis in zip(evals, BASIS, strict=True):
        result = add(result, qm_mul(value, basis))
    return result


@dataclass(frozen=True)
class AirTranscript:
    public_digest: bytes
    trace_digest: bytes
    composition_alpha: tuple
    pcs: Transcript

    def verify_oods(self, statement):
        x, _ = self.pcs.sample_point
        # For four canonical trace rows, Stwo's coset vanishing and the
        # degree-two split's recombination factor are both double_x(x).
        vanishing = sub(scale(qm_mul(x, x), 2), ONE)
        trace, composition = (tuple(map(limbs, tree)) for tree in statement.samples)
        a, b = trace
        numerator = sub(sub(b, qm_mul(a, a)), (statement.offset, 0, 0, 0))
        quotient = qm_mul(numerator, qm_inverse(vanishing))
        left = from_partial_evals(composition[:4])
        right = from_partial_evals(composition[4:])
        if add(left, qm_mul(vanishing, right)) != quotient:
            raise ValueError("AIR OODS quotient does not match the composition samples")
        return quotient


@dataclass(frozen=True)
class AirStatement:
    offset: int
    trace_root: bytes
    composition_root: bytes
    samples: tuple
    circle_root: bytes
    line_root: bytes
    final_constant: bytes

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict) or raw.keys() != STATEMENT_FIELDS or raw["profile"] != AIR_PROFILE:
            raise ValueError(f"expected a complete {AIR_PROFILE} statement")
        offset = raw["offset"]
        if type(offset) is not int or not 0 <= offset < P:
            raise ValueError("AIR offset must be canonical M31")
        samples = raw["samples"]
        if (not isinstance(samples, list) or len(samples) != len(COLUMN_COUNTS)
                or any(not isinstance(tree, list) or len(tree) != count
                       for tree, count in zip(samples, COLUMN_COUNTS, strict=True))):
            raise ValueError("expected two trace samples and eight composition samples")
        return cls(offset, hash_bytes(raw["trace_root"]), hash_bytes(raw["composition_root"]),
                   tuple(tuple(map(qm_bytes, tree)) for tree in samples), hash_bytes(raw["circle_root"]),
                   hash_bytes(raw["line_root"]), qm_bytes(raw["final_constant"]))

    @property
    def roots(self):
        return self.trace_root, self.composition_root

    def sample_limbs(self):
        return tuple(map(limbs, chain.from_iterable(self.samples)))

    def transcript(self):
        config_digest = initial_config_digest()
        public_digest = digest(config_digest + le(self.offset))
        preprocessed_digest = digest(public_digest + EMPTY_ROOT)
        trace_digest = digest(preprocessed_digest + self.trace_root)
        composition_digest = digest(trace_digest + self.composition_root)
        pcs = opening_transcript(config_digest, composition_digest, chain.from_iterable(self.samples), self)
        return AirTranscript(public_digest, trace_digest, challenge(trace_digest), pcs)


def air_packet(proof, statement):
    [pre_root, *roots] = proof["commitments"]
    [pre_samples, *samples] = proof["sampled_values"]
    [pre_decommitment, *decommitments] = proof["decommitments"]
    [pre_columns, *columns] = proof["queried_values"]
    if (proof["config"] != CONFIG or type(proof["proof_of_work"]) is not int or proof["proof_of_work"] != POW_NONCE
            or bytes(pre_root) != EMPTY_ROOT or pre_samples or pre_columns or native_path(pre_decommitment, 0)
            or tuple(map(bytes, roots)) != statement.roots or len(samples) != len(COLUMN_COUNTS)
            or tuple(map(len, columns)) != COLUMN_COUNTS or len(decommitments) != len(COLUMN_COUNTS)
            or tuple(tuple(native_qm_bytes(value) for [value] in tree) for tree in samples) != statement.samples):
        raise ValueError("native AIR proof differs from the public statement or fixed configuration")
    packet = witness_packet(proof["fri_proof"], statement)
    for tree, decommitment in zip(columns, decommitments, strict=True):
        row = [value for [value] in tree]
        if any(type(value) is not int or not 0 <= value < P for value in row):
            raise ValueError("noncanonical M31 in native AIR opening")
        packet += b"".join(map(le, row)) + native_path(decommitment, CIRCLE_LOG)
    return packet
