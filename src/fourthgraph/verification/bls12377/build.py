"""Lower the BLS12-377 Forth verifier and produce its bound template descriptor."""

from dataclasses import dataclass
from hashlib import sha256
from itertools import chain
from pathlib import Path

from fourthgraph.bsv.script import asm, number, push
from fourthgraph.compiler.source import (
    MAX_EXPANSION, PROJECT_VERSION, CompileError, check_word_expansion, expanded,
)
from fourthgraph.compiler.wordsets import TYPES
from fourthgraph.verification.bls12381.build import Stage, VerifierSource
from fourthgraph.verification.bls12381.projective_cofactor import g2_add_line
from fourthgraph.verification.bls12381.verifier import (
    check_g1, proof_stack, require_affine, require_fixed_msm_claim, unpack_packet, unpack_unsigned_slots,
)
from fourthgraph.verification.msm import require_signed_msm_claim, signed_msm_windows

from .field import (
    AUTO_FP2, BETA, DIRECT_CROSS_PRODUCTS, FP2_KERNELS, FP2_RULES, HOST, KARATSUBA, PSI_X, PSI_Y, Q, R, SEED, SEED_BITS,
    Curve377, ScriptField377, Tower377, fp2_formula,
)
from .template import (
    CLAIM_PACKET_BYTES, FIELD_BYTES, G1, PACKET_BYTES, PROFILE, PUBLIC_CODEC, PUBLIC_PROFILE, PUBLIC_RELEASE,
    SCALAR_BYTES, canonical_json, canonical_key, prepare_key, prepare_public_key, public_arity,
)

ENTRY = "verify-bls377-proof"
PUBLIC_ENTRY = "verify-bls377-public"
ABI = "fourthgraph-proof-template-v1"
DOMAIN = b"4thGraph proof template v1\x00"
PACKET_LIMBS = PACKET_BYTES // FIELD_BYTES
JACOBIAN = "jacobian"
HOMOGENEOUS_PAIRED = "homogeneous-paired"
HOMOGENEOUS_ZERO_ROUNDS = "homogeneous-zero-rounds"
MILLER_KERNELS = (JACOBIAN, HOMOGENEOUS_PAIRED, HOMOGENEOUS_ZERO_ROUNDS)
COMPACT_STACK = "compact"
SOURCE_ORDER = "source-order"
STACK_SCHEDULES = (COMPACT_STACK, SOURCE_ORDER)
ZERO_ROUND_FP2_BITS = 1568
FUSED_PUBLIC_FP2_BITS = 2304
PUBLIC_BASELINE = "baseline"
PUBLIC_COMPACT = "compact"
PUBLIC_FUSED = "compact-fused"
PUBLIC_PLANS = (PUBLIC_BASELINE, PUBLIC_COMPACT, PUBLIC_FUSED)
OPTIMIZED_PUBLIC_RELEASE = "0.6.0"


def stage(takes, gives, method, argument=None):
    return Stage(tuple(takes.split()), tuple(gives.split()), method, argument)


VOCABULARY = {
    "bls377-read-witness": stage("", "proof-packet", "read_witness"),
    "bls377-check-a": stage("proof-packet", "checked-a", "check_g1_point", 0),
    "bls377-check-c": stage("checked-a", "checked-ac", "check_g1_point", 2),
    "bls377-check-b": stage("checked-ac", "checked-curve", "check_b"),
    "bls377-miller-begin": stage("checked-curve", "miller-ready", "begin"),
    "bls377-fp12-square": stage("miller-ready", "miller-square", "square"),
    "bls377-b-tangent": stage("miller-square", "miller-b-tangent", "b_tangent"),
    "bls377-delta-tangent": stage("miller-b-tangent", "miller-doubled", "delta_line", 0),
    "bls377-finish-zero": stage("miller-doubled", "miller-ready", "finish_round", "0"),
    "bls377-b-chord": stage("miller-doubled", "miller-b-chord", "b_chord"),
    "bls377-delta-chord": stage("miller-b-chord", "miller-chord", "delta_line", 1),
    "bls377-mix-hint": stage("miller-chord", "miller-hint", "mix_hint"),
    "bls377-finish-one": stage("miller-hint", "miller-ready", "finish_round", "1"),
    "bls377-check-b-subgroup": stage("miller-ready", "miller-checked", "check_b_subgroup"),
    "bls377-multiply-fixed": stage("miller-checked", "miller-fixed", "multiply_fixed"),
    "bls377-multiply-conjugate-frobenius": stage("miller-fixed", "fp12-residue", "multiply_frobenius"),
    "bls377-require-nonzero-fp6-coset": stage("fp12-residue", "groth16-verified", "require_fp6_coset"),
}
STACK_TYPES = TYPES | {kind for word in VOCABULARY.values() for kind in (*word.takes, *word.gives)}
PUBLIC_WORDS = {
    "bls377-check-public": stage("checked-curve", "checked-public", "check_public"),
    "bls377-miller-begin-public": stage("checked-public", "miller-ready", "begin_public"),
}


@dataclass
class MillerState:
    a: tuple
    b: tuple
    minus_c: tuple
    hint: tuple
    current: tuple
    accumulator: tuple
    steps: int = 0
    proof_line: tuple | None = None
    gamma: tuple | None = None


class Stages377:
    homogeneous = False
    input_count = PACKET_LIMBS

    def __init__(self, key, public, formula, *, compact, fp2_candidates=()):
        self.fixed, self.delta = self.prepare_pairings(key, public)
        self.field = ScriptField377(self.input_count, formula, compact=compact, fp2_candidates=fp2_candidates)
        self.tower = Tower377(self.field, sparse=compact, defer_reductions=compact,
                              mul2_kernel=self.field.multiply2)
        self.g1 = Curve377(self.tower)
        self.g2 = Curve377(self.tower, twist=True)

    def read_witness(self):
        return proof_stack(self.field.graph.inputs[:PACKET_LIMBS])

    prepare_pairings = staticmethod(prepare_key)

    def check_g1_point(self, proof, index):
        check_g1(self.tower, proof[index], pair_doubles=self.tower.defer_reductions,
                 curve_type=Curve377, seed=SEED, beta=BETA)
        return proof

    def check_b(self, proof):
        self.field.all(self.field.equal(limb, 0) for limb in self.g2.equation(proof[1]))
        return proof

    def begin(self, proof):
        a, b, c, hint = proof
        return MillerState(a, b, self.g1.negate(c), hint, (*b, self.g2.one), hint)

    def square(self, state):
        state.accumulator = self.tower.square12(state.accumulator)
        return state

    def b_tangent(self, state):
        x, _, z = state.current
        curve = self.g2
        state.current, slope, yy = curve.double(state.current)
        zz = curve.square(z)
        intercept = curve.sub(curve.mul(slope, x), curve.scale(yy, 2))
        line = self.tower.evaluated_line(state.a, intercept, curve.mul(slope, zz),
                                         curve.mul(state.current[2], zz))
        state.accumulator = self.tower.mul_line(state.accumulator, line)
        return state

    def b_chord(self, state):
        state.current, slope = self.g2.add_mixed(state.current, state.b)
        denominator = state.current[2]
        bx, by = state.b
        intercept = self.g2.sub(self.g2.mul(slope, bx), self.g2.mul(denominator, by))
        line = self.tower.evaluated_line(state.a, intercept, slope, denominator)
        state.accumulator = self.tower.mul_line(state.accumulator, line)
        return state

    def evaluated_delta_line(self, state, index):
        if state.steps >= len(SEED_BITS) or index >= len(self.delta[state.steps]):
            raise CompileError("Forth Miller line does not match the positive BLS12-377 seed")
        return self.tower.evaluated_line(state.minus_c, *self.delta[state.steps][index])

    def delta_line(self, state, index):
        line = self.evaluated_delta_line(state, index)
        state.accumulator = self.tower.mul_line(state.accumulator, line)
        return state

    def mix_hint(self, state):
        state.accumulator = self.tower.mul12(state.accumulator, state.hint)
        return state

    def finish_round(self, state, bit):
        if state.steps >= len(SEED_BITS) or SEED_BITS[state.steps] != bit:
            raise CompileError("Forth Miller round does not match the positive BLS12-377 seed")
        state.steps += 1
        return state

    def check_b_subgroup(self, state):
        if state.steps != len(SEED_BITS):
            raise CompileError("Forth Miller schedule ended before the last BLS12-377 round")
        bx, by = map(self.tower.conjugate2, state.b)
        psi = self.tower.mul2(bx, PSI_X), self.tower.mul2(by, PSI_Y)
        require_affine(self.tower, self.g2, state.current, psi, homogeneous=self.homogeneous)
        return state

    def multiply_fixed(self, state):
        state.accumulator = self.tower.mul12(state.accumulator, self.fixed)
        return state

    def multiply_frobenius(self, state):
        factor = self.tower.conjugate12(self.tower.frobenius12(state.hint))
        return self.tower.mul12(state.accumulator, factor)

    def require_fp6_coset(self, residue):
        # A nonzero result in Fp6 or w*Fp6 has quotient order dividing two.
        # Exactly one half must be nonzero, so the zero hint cannot pass.
        nonzero = []
        for half in residue:
            result = 0
            for limb in chain.from_iterable(half):
                result = self.field.op("OP_BOOLOR", result, self.field.nonzero(limb))
            nonzero.append(result)
        self.field.all((self.field.op("OP_NUMNOTEQUAL", *nonzero),))

    def unpack(self):
        return unpack_packet(PACKET_LIMBS, modulus=Q)

    def compile(self, *, compact, reorder=True):
        return (asm("OP_DEPTH OP_1 OP_NUMEQUALVERIFY") + self.unpack()
                + self.field.compile(compact=compact, reorder=reorder)
                + asm("OP_1" if compact else "OP_VERIFY OP_1"))


class HomogeneousStages377(Stages377):
    """Lower each Forth line pair with homogeneous G2 coordinates (X/Z, Y/Z)."""

    homogeneous = True

    def b_tangent(self, state):
        curve = self.g2
        f = self.field
        x, y, z = state.current
        yy, zz = curve.square(y), curve.square(z)
        # E = 3 Z²/u with u² = -5. The real limb of Z²/u is zz[1].
        e = f.mul(3, zz[1]), f.mul(3 * curve.b[1] % Q, zz[0])
        three_e = curve.scale(e, 3)
        denominator = curve.scale(curve.mul(y, z), 2)
        # Scale all three output coordinates by four to remove the halvings.
        nx = curve.mul(curve.scale(curve.mul(x, y), 2), curve.sub(yy, three_e))
        ny = curve.sub(curve.square(curve.add(yy, three_e)), curve.scale(curve.square(e), 12))
        nz = curve.scale(curve.mul(yy, denominator), 4)
        state.current = tuple(map(curve.reduce, (nx, ny, nz)))
        state.proof_line = self.tower.evaluated_line(
            state.a, curve.sub(yy, e), curve.scale(curve.square(x), 3), denominator,
        )
        return state

    def b_chord(self, state):
        state.current, intercept, slope, denominator = g2_add_line(self.g2, state.current, state.b)
        state.proof_line = self.tower.evaluated_line(state.a, intercept, slope, denominator)
        return state

    def delta_line(self, state, index):
        # Both point updates preserve Z = 0. The final finite subgroup check
        # therefore also excludes a zero denominator in any earlier line.
        line = self.evaluated_delta_line(state, index)
        state.accumulator = self.tower.mul_line_pair(state.accumulator, state.proof_line, line)
        state.proof_line = None
        return state


class ZeroRoundStages377(HomogeneousStages377):
    """Fuse the accumulator square and both tangents in rounds with seed bit zero."""

    def __init__(self, key, public, formula, *, compact, fp2_candidates=()):
        super().__init__(key, public, formula, compact=compact, fp2_candidates=fp2_candidates)
        self.delta = tuple(tuple(self.normalize_delta(line) for line in lines) for lines in self.delta)

    @staticmethod
    def normalize_delta(line):
        # A nonzero Fp factor preserves the final coset in Fp12*/Fp6*.
        intercept, slope, factor = HOST.normalize_fixed_line(line)
        return intercept, slope, (factor, 0)

    @staticmethod
    def zero_round(state):
        return SEED_BITS[state.steps:state.steps + 1] == "0"

    def square(self, state):
        if self.zero_round(state):
            return state
        return super().square(state)

    def delta_line(self, state, index):
        if not self.zero_round(state):
            return super().delta_line(state, index)
        line = self.evaluated_delta_line(state, index)
        state.accumulator = self.tower.square_mul_line_pair(state.accumulator, state.proof_line, line)
        state.proof_line = None
        return state


class PublicStages377(ZeroRoundStages377):
    """Authenticate the public MSM, then evaluate the fixed gamma lines at -VK_x."""

    def __init__(self, key, public, formula, *, compact, fp2_candidates=()):
        self.arity = public_arity(key)
        self.input_count = PACKET_LIMBS + 2 + self.arity
        self.key = key
        super().__init__(key, public, formula, compact=compact, fp2_candidates=fp2_candidates)

    def prepare_pairings(self, key, public):
        fixed, delta, gamma = prepare_public_key(key)
        self.gamma_lines = tuple(tuple(self.normalize_delta(line) for line in lines) for lines in gamma)
        return fixed, delta

    def unpack(self):
        return (number(CLAIM_PACKET_BYTES) + asm("OP_SPLIT OP_TOALTSTACK")
                + unpack_packet(PACKET_LIMBS + 2, modulus=Q)
                + asm("OP_FROMALTSTACK") + unpack_unsigned_slots(((SCALAR_BYTES, R),) * self.arity))

    def check_public(self, proof):
        gx, gy, *values = self.field.graph.inputs[PACKET_LIMBS:]
        finite = self.require_public_claim(values, (gx, gy))
        return proof, (self.g1.negate((gx, gy)), finite)

    def require_public_claim(self, values, claim):
        terms = ((value, point, R.bit_length()) for value, point in zip(values, self.key.ic[1:], strict=True))
        return require_fixed_msm_claim(self.g1, G1, self.key.ic[0], terms, claim)

    def begin_public(self, checked):
        proof, gamma = checked
        state = self.begin(proof)
        state.gamma = gamma
        return state

    def delta_line(self, state, index):
        state = super().delta_line(state, index)
        state.accumulator = self.tower.mul_line(state.accumulator, self.evaluated_gamma_line(state, index))
        return state

    def evaluated_gamma_line(self, state, index):
        point, finite = state.gamma
        intercept, slope, factor = self.gamma_lines[state.steps][index]
        line = self.tower.evaluated_line(point, intercept, slope, factor)
        # At infinity the checked (0,0) coordinates leave intercept*w^3,
        # which vanishes in the quotient by Fp6* and w*Fp6*. If that
        # intercept is zero, use the multiplicative identity instead.
        if intercept == (0, 0):
            line = ((self.field.select(finite, line[0][0], 1), 0), *line[1:])
        return line


class CompactPublicStages377(PublicStages377):
    def __init__(self, key, public, formula, *, compact, fp2_candidates=()):
        super().__init__(key, public, formula, compact=compact, fp2_candidates=fp2_candidates)
        self.tower.direct_lines = True

    def require_public_claim(self, values, claim):
        # prepare_public_key checked every IC point. The range check in
        # unpack() proves scalars lie below R, and table points stay in G1.
        windows = (window for index, base in enumerate(self.key.ic[1:])
                   for window in signed_msm_windows(G1, index, base, R - 1))
        return require_signed_msm_claim(self.g1, G1, self.key.ic[0], enumerate(values), windows, claim,
                                        table="deferred-doubling-slopes")


class FusedPublicStages377(CompactPublicStages377):
    def delta_line(self, state, index):
        delta = self.evaluated_delta_line(state, index)
        gamma = self.evaluated_gamma_line(state, index)
        state.accumulator = self.tower.mul_line_triple(state.accumulator, state.proof_line, delta, gamma,
                                                       square=self.zero_round(state))
        state.proof_line = None
        return state


def compile_public_template(key, source_path, *, plan=PUBLIC_BASELINE):
    if plan not in PUBLIC_PLANS:
        raise ValueError(f"unknown fixed-VK arithmetic plan {plan!r}")
    return _compile_template(key, None, source_path, compact=True, miller_kernel=HOMOGENEOUS_ZERO_ROUNDS,
                             fp2_kernel=AUTO_FP2, stack_schedule=COMPACT_STACK, public_plan=plan)


def compile_template(key, public, source_path, *, compact=True, miller_kernel=JACOBIAN, fp2_kernel=KARATSUBA,
                     stack_schedule=COMPACT_STACK):
    return _compile_template(key, public, source_path, compact=compact, miller_kernel=miller_kernel,
                             fp2_kernel=fp2_kernel, stack_schedule=stack_schedule, public_plan=None)


def _compile_template(key, public, source_path, *, compact, miller_kernel, fp2_kernel, stack_schedule, public_plan):
    if miller_kernel not in MILLER_KERNELS:
        raise ValueError(f"unknown BLS12-377 Miller kernel {miller_kernel!r}")
    if stack_schedule not in STACK_SCHEDULES or (not compact and stack_schedule != COMPACT_STACK):
        raise ValueError(f"unsupported BLS12-377 stack schedule {stack_schedule!r}")
    if miller_kernel != JACOBIAN and not compact:
        raise ValueError("homogeneous Miller kernels require compact arithmetic lowering")
    if fp2_kernel not in FP2_KERNELS:
        raise ValueError(f"unknown BLS12-377 Fp2 kernel {fp2_kernel!r}")
    source_path = Path(source_path)
    source = source_path.read_bytes()
    formula_name = "fp2.fth" if miller_kernel == JACOBIAN else "fp2-paired.fth"
    formula_source = source_path.with_name(formula_name).read_bytes()
    dynamic = public_plan is not None
    entry, profile = (PUBLIC_ENTRY, PUBLIC_PROFILE) if dynamic else (ENTRY, PROFILE)
    vocabulary = VOCABULARY | PUBLIC_WORDS if dynamic else VOCABULARY
    stack_types = STACK_TYPES | {"checked-public"} if dynamic else STACK_TYPES
    frontend = VerifierSource(source.decode(), vocabulary=vocabulary, stack_types=stack_types,
                              backend=profile, source_path=source_path)
    word = frontend.words.get(entry)
    if word is None or (word.takes, word.gives) != ((), ("groth16-verified",)):
        raise CompileError(f"{entry} requires stack effect -- groth16-verified")
    check_word_expansion(word, MAX_EXPANSION)
    stages_type = {
        JACOBIAN: Stages377,
        HOMOGENEOUS_PAIRED: HomogeneousStages377,
        HOMOGENEOUS_ZERO_ROUNDS: ZeroRoundStages377,
    }[miller_kernel] if not dynamic else {
        PUBLIC_BASELINE: PublicStages377,
        PUBLIC_COMPACT: CompactPublicStages377,
        PUBLIC_FUSED: FusedPublicStages377,
    }[public_plan]
    input_bits = ZERO_ROUND_FP2_BITS if miller_kernel == HOMOGENEOUS_ZERO_ROUNDS else None
    if public_plan == PUBLIC_FUSED:
        input_bits = FUSED_PUBLIC_FP2_BITS
    rules = FP2_RULES if fp2_kernel == DIRECT_CROSS_PRODUCTS else ()
    formula = fp2_formula(formula_source, rules, input_bits=input_bits)
    fp2_candidates = ()
    if fp2_kernel == AUTO_FP2:
        expanded_fp2 = fp2_formula(formula_source, FP2_RULES, input_bits=input_bits)
        fp2_candidates = ((KARATSUBA, formula), (DIRECT_CROSS_PRODUCTS, expanded_fp2))
    stages = stages_type(key, public, formula, compact=compact, fp2_candidates=fp2_candidates)
    stack = []
    for instruction, token in expanded(word.body):
        if not isinstance(instruction, Stage):
            raise token.error("expected a typed BLS12-377 verifier primitive")
        start = len(stack) - len(instruction.takes)
        args = stack[start:]
        if instruction.argument is not None:
            args.append(instruction.argument)
        result = getattr(stages, instruction.method)(*args)
        stack[start:] = (result,)
    body = stages.compile(compact=compact, reorder=stack_schedule == COMPACT_STACK)
    descriptor = {
        "abi": ABI,
        "profile": profile,
        "compiler": PROJECT_VERSION,
        "entry": entry,
        "script_era": "chronicle",
        "stack_schedule": stack_schedule if compact else "baseline",
        "vk_sha256": sha256(canonical_key(key)).hexdigest(),
        "forth_sha256": {"verifier": sha256(source).hexdigest(), "fp2": sha256(formula_source).hexdigest()},
        "body_sha256": sha256(body).hexdigest(),
        "packet_bytes": PACKET_BYTES,
        "fp_modulus_le": Q.to_bytes(FIELD_BYTES, "little").hex(),
    }
    if dynamic:
        descriptor.update(release=PUBLIC_RELEASE, proof_profile=PROFILE, public_arity=stages.arity,
                          public_codec=PUBLIC_CODEC, fr_modulus_le=R.to_bytes(SCALAR_BYTES, "little").hex(),
                          packet_bytes=CLAIM_PACKET_BYTES + stages.arity * SCALAR_BYTES)
        descriptor["forth_sha256"]["imports"] = {item.name: item.sha256 for item in frontend.library_imports}
        if public_plan != PUBLIC_BASELINE:
            descriptor.update(release=OPTIMIZED_PUBLIC_RELEASE, public_plan=public_plan)
    else:
        descriptor["public"] = list(map(str, public))
    if miller_kernel != JACOBIAN:
        descriptor["miller_kernel"] = miller_kernel
    if input_bits is not None:
        descriptor["fp2_input_bits"] = input_bits
    if fp2_kernel != KARATSUBA:
        descriptor["fp2_kernel"] = fp2_kernel
    if fp2_kernel == AUTO_FP2:
        descriptor["fp2_choices"] = dict(stages.field.fp2_choices)
    template_id = sha256(DOMAIN + canonical_json(descriptor)).digest()
    script = push(template_id) + asm("OP_DROP") + body
    return script, {**descriptor, "template_id": template_id.hex(), "lock_sha256": sha256(script).hexdigest(),
                    "lock_bytes": len(script)}
