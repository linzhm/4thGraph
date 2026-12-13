"""The fixed Stwo 2.3.0 unpacked BLAKE2s Circle FRI profile."""

from dataclasses import dataclass
from hashlib import blake2s

P = 2**31 - 1
PROFILE = "stwo-2.3.0-blake2s-circle-fri-log2-v1"
CIRCLE_LOG = 3
LINE_LOG = CIRCLE_LOG - 1
QM_BYTES = 16
HASH_BYTES = 32
PACKET_BYTES = 2 * QM_BYTES + (CIRCLE_LOG + LINE_LOG - 2) * HASH_BYTES
STATEMENT_FIELDS = {"profile", "circle_root", "line_root", "final_constant", "query_value"}


def le(value):
    return value.to_bytes(4, "little")


def qm_bytes(limbs):
    if (not isinstance(limbs, list) or len(limbs) != 4
            or any(type(x) is not int or not 0 <= x < P for x in limbs)):
        raise ValueError("QM31 requires four canonical M31 limbs")
    return b"".join(map(le, limbs))


def hash_bytes(raw):
    if not isinstance(raw, str) or len(raw) != 2 * HASH_BYTES:
        raise ValueError("a root must be 32 bytes of hexadecimal")
    value = bytes.fromhex(raw)
    if value.hex() != raw:
        raise ValueError("a root must use canonical lowercase hexadecimal")
    return value


def digest(raw):
    return blake2s(raw).digest()


def draw(digest_bytes, counter):
    return digest(digest_bytes + le(counter) + b"\0")


def challenge(digest_bytes):
    # Stwo rejection-samples all eight u32s and takes the first four limbs.
    for counter in range(2**32):
        block = draw(digest_bytes, counter)
        words = [int.from_bytes(block[i:i + 4], "little") for i in range(0, HASH_BYTES, 4)]
        if all(word < 2 * P for word in words):
            return tuple(word % P for word in words[:4])
    raise ValueError("the BLAKE2s challenge exhausted the Stwo draw counter")


def circle_add(left, right):
    x, y = left
    u, v = right
    return ((x * u - y * v) % P, (x * v + y * u) % P)


def circle_point(exponent):
    point, base = (1, 0), (2, 1268011823)
    while exponent:
        if exponent & 1:
            point = circle_add(point, base)
        base = circle_add(base, base)
        exponent >>= 1
    return point


def half_odds_point(even_position, log_size):
    # Even bit-reversed positions are in the first half of CircleDomain.
    index = int(f"{even_position:0{log_size}b}"[::-1], 2)
    return circle_point((1 + 4 * index) << (31 - (CIRCLE_LOG + 1)))


@dataclass(frozen=True)
class Statement:
    circle_root: bytes
    line_root: bytes
    final_constant: bytes
    query_value: bytes

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict) or raw.keys() != STATEMENT_FIELDS or raw["profile"] != PROFILE:
            raise ValueError(f"expected a complete {PROFILE} statement")
        return cls(hash_bytes(raw["circle_root"]), hash_bytes(raw["line_root"]),
                   qm_bytes(raw["final_constant"]), qm_bytes(raw["query_value"]))

    def transcript(self):
        circle_digest = digest(bytes(HASH_BYTES) + self.circle_root)
        line_digest = digest(circle_digest + self.line_root)
        final_digest = digest(line_digest + self.final_constant)
        query = draw(final_digest, 0)[0] & ((1 << CIRCLE_LOG) - 1)
        return challenge(circle_digest), challenge(line_digest), query


def native_qm_bytes(value):
    first, second = value
    if len(first) != 2 or len(second) != 2:
        raise ValueError("native QM31 must contain two pairs of M31 limbs")
    return qm_bytes(first + second)


def native_sibling(layer):
    [value] = layer["fri_witness"]
    return native_qm_bytes(value)


def native_path(decommitment, length):
    path = decommitment["hash_witness"]
    if len(path) != length or any(len(node) != HASH_BYTES for node in path):
        raise ValueError("unexpected Stwo Merkle witness shape")
    return b"".join(map(bytes, path))


def witness_packet(proof, statement):
    circle = proof["first_layer"]
    [line] = proof["inner_layers"]
    last = proof["last_layer_poly"]
    [constant] = last["coeffs"]
    if (bytes(circle["commitment"]) != statement.circle_root
            or bytes(line["commitment"]) != statement.line_root
            or last["log_size"] != 0
            or native_qm_bytes(constant) != statement.final_constant):
        raise ValueError("native proof commitments or constant differ from the public FRI statement")
    return (native_sibling(circle) + native_path(circle["decommitment"], CIRCLE_LOG - 1)
            + native_sibling(line) + native_path(line["decommitment"], LINE_LOG - 1))
