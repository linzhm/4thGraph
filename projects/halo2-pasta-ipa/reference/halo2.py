"""Independent verifier for one Zcash Halo2 0.3.2 profile over Pallas."""

from dataclasses import dataclass
from hashlib import blake2b, sha256

from fourthgraph.compiler.curve_windows import Curve, _add as affine_add

P = 0x40000000000000000000000000000000224698FC094CF91B992D30ED00000001
R = 0x40000000000000000000000000000000224698FC0994A8DD8C46EB2100000001
K = 3
N = 1 << K
WORD = 32
PROOF_BYTES = 19 * WORD
PALLAS = Curve("pallas", P, R, 0, 5, (P - 1, 2))
# These hashes bind the verifier to Params::new(3) and to the circuit in prover/src/main.rs.
PARAMETERS_SHA256 = "6983c94f529842fef70117753bde985b60f69e18353e3bcd6d64bdf6534c3e71"
VK_SHA256 = "3a20426aa1015be84cbf6bdc8af3a905b6329e450ee350dcbc0bff5b4af4db7d"


def le(value):
    return value.to_bytes(WORD, "little")


def scalar(raw):
    value = int.from_bytes(raw, "little")
    if len(raw) != WORD or value >= R:
        raise ValueError("noncanonical Fq encoding")
    return value


def sqrt_fp(value):
    """Tonelli–Shanks for Fp, where 5 is a quadratic nonresidue."""
    if value == 0:
        return 0
    if pow(value, (P - 1) // 2, P) != 1:
        raise ValueError("Pallas encoding is off curve")
    m = 32
    odd = (P - 1) >> m
    c = pow(5, odd, P)
    x, t = pow(value, (odd + 1) // 2, P), pow(value, odd, P)
    while t != 1:
        i, square = 1, t * t % P
        while square != 1:
            i += 1
            square = square * square % P
        b = pow(c, 1 << (m - i - 1), P)
        c = b * b % P
        x, t, m = x * b % P, t * c % P, i
    return x


def point(raw):
    encoded = int.from_bytes(raw, "little")
    sign, x = encoded >> 255, encoded & ((1 << 255) - 1)
    if len(raw) != WORD or x >= P or encoded == 0:
        raise ValueError("noncanonical or infinite Pallas encoding")
    y = sqrt_fp((pow(x, 3, P) + 5) % P)
    if y & 1 != sign:
        y = (-y) % P
    if y & 1 != sign:
        raise ValueError("noncanonical Pallas sign")
    return x, y


def msm(terms):
    """Evaluate an MSM via the compiler's generic short Weierstrass addition."""
    terms = tuple((s % R, p) for s, p in terms)
    acc = None
    for bit in reversed(range(R.bit_length())):
        acc = affine_add(PALLAS, acc, acc)
        for s, p in terms:
            if (s >> bit) & 1:
                acc = affine_add(PALLAS, acc, p)
    return acc


@dataclass(frozen=True)
class Profile:
    g: tuple
    lagrange_zero: tuple
    w: tuple
    u: tuple
    vk_scalar: int

    @classmethod
    def from_bytes(cls, params, vk):
        if sha256(params).hexdigest() != PARAMETERS_SHA256 or sha256(vk).hexdigest() != VK_SHA256:
            raise ValueError("parameters or verification key differ from the pinned profile")
        words = tuple(point(params[i:i + WORD]) for i in range(4, len(params), WORD))
        return cls(words[:N], words[N], words[-2], words[-1], scalar(vk))


class Transcript:
    def __init__(self, proof):
        self.proof = proof
        self.offset = 0
        self.hash = blake2b(digest_size=64, person=b"Halo2-Transcript")

    def read(self):
        word = self.proof[self.offset:self.offset + WORD]
        self.offset += WORD
        if len(word) != WORD:
            raise ValueError("truncated Halo2 proof")
        return word

    def common_scalar(self, value):
        self.hash.update(b"\x02" + le(value))

    def common_point(self, value):
        if value is None:
            raise ValueError("infinite transcript point")
        x, y = value
        self.hash.update(b"\x01" + le(x) + le(y))

    def read_scalar(self):
        value = scalar(self.read())
        self.common_scalar(value)
        return value

    def read_point(self):
        value = point(self.read())
        self.common_point(value)
        return value

    def challenge(self):
        self.hash.update(b"\x00")
        return int.from_bytes(self.hash.digest(), "little") % R

    def finish(self):
        if self.offset != len(self.proof):
            raise ValueError("trailing Halo2 proof bytes")


def inverse(value):
    if value % R == 0:
        raise ValueError("zero transcript denominator")
    return pow(value, -1, R)


@dataclass(frozen=True)
class Quotient:
    x: int
    instance: int
    advice: int
    fixed: int
    h: int


def quotient(public, x, instance, advice, fixed):
    """Check the known Lagrange evaluations and derive the untransmitted h(x)."""
    vanishing = (pow(x, N, R) - 1) % R
    if vanishing == 0 or fixed != vanishing * inverse(N * (x - 1)) % R:
        raise ValueError("incorrect row-zero selector evaluation")
    if instance != public * fixed % R:
        raise ValueError("incorrect public instance evaluation")
    h = fixed * (advice * advice - instance) * inverse(vanishing) % R
    return Quotient(x, instance, advice, fixed, h)


def reduce_halo2(profile, public, transcript):
    """Replay PLONK and the single-set multi-opening reduction for this circuit."""
    instance_commitment = msm(((public, profile.lagrange_zero), (1, profile.w)))
    fixed_commitment = affine_add(PALLAS, profile.lagrange_zero, profile.w)
    transcript.common_scalar(profile.vk_scalar)
    transcript.common_point(instance_commitment)
    advice_commitment = transcript.read_point()
    # Theta, beta and gamma are squeezed even for an empty lookup/permutation set.
    for _ in range(3):
        transcript.challenge()
    random_commitment = transcript.read_point()
    transcript.challenge()  # y has no effect with one gate polynomial.
    h0, h1 = transcript.read_point(), transcript.read_point()
    x = transcript.challenge()
    instance, advice, fixed, random = (transcript.read_scalar() for _ in range(4))
    evaluations = quotient(public, x, instance, advice, fixed)

    x1 = transcript.challenge()
    transcript.challenge()  # x2 has no effect with one query set.
    f_commitment = transcript.read_point()
    x3 = transcript.challenge()
    q_eval = transcript.read_scalar()
    x4 = transcript.challenge()

    # Each polynomial is opened at x. In query order the powers of x1 descend.
    terms = (
        (pow(x1, 4, R), instance_commitment),
        (pow(x1, 3, R), advice_commitment),
        (pow(x1, 2, R), fixed_commitment),
        (x1, h0),
        (x1 * pow(x, N, R), h1),
        (1, random_commitment),
        (x4, f_commitment),
    )
    folded_eval = ((((instance * x1 + advice) * x1 + fixed) * x1 + evaluations.h) * x1 + random) % R
    f_eval = (q_eval - folded_eval) * inverse(x3 - x) % R
    return terms, x3, (f_eval * x4 + q_eval) % R, evaluations


def ipa_terms(profile, commitment_terms, x, evaluation, transcript):
    """Reduce one IPA opening to a zero MSM, under the caller's transcript and claim."""
    s_commitment = transcript.read_point()
    xi, z = transcript.challenge(), transcript.challenge()
    terms = [*commitment_terms, (-evaluation, profile.g[0]), (xi, s_commitment)]
    rounds = []
    for _ in range(K):
        left, right = transcript.read_point(), transcript.read_point()
        u = transcript.challenge()
        rounds.append(u)
        terms.extend(((inverse(u), left), (u, right)))
    c, f = transcript.read_scalar(), transcript.read_scalar()
    coefficients = [-c % R]
    b = 1
    for u in reversed(rounds):
        coefficients.extend(s * u % R for s in coefficients[:])
        b = b * (1 + u * x) % R
        x = x * x % R
    terms.extend(zip(coefficients, profile.g, strict=True))
    terms.extend(((-c * b * z, profile.u), (-f, profile.w)))
    return tuple(terms)


def verify_ipa(profile, commitment, x, evaluation, transcript):
    """Check a single opening after its claim has been absorbed by the caller."""
    if msm(ipa_terms(profile, commitment, x, evaluation, transcript)) is not None:
        raise ValueError("IPA opening equation failed")


def verify(profile, public_raw, proof):
    """Accept exactly one canonical public scalar and a complete profile proof."""
    public = scalar(public_raw)
    if len(proof) != PROOF_BYTES:
        raise ValueError("incorrect Halo2 proof size")
    transcript = Transcript(proof)
    commitment, x, evaluation, _ = reduce_halo2(profile, public, transcript)
    verify_ipa(profile, commitment, x, evaluation, transcript)
    transcript.finish()
