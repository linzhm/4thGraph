"""Compile a statement-specific Halo2 proof lock and its witness encoding."""

from dataclasses import dataclass
from functools import cache, reduce
from pathlib import Path

from fourthgraph.bsv.script import asm, number, push
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.compiler.script.graph import Graph

from blake2b_script import Blake2b
from halo2 import K, N, P, PROOF_BYTES, R, Transcript, WORD, inverse, le, msm, point, reduce_halo2, scalar

POINT_WORDS = (0, 1, 2, 3, 8, 10, 11, 12, 13, 14, 15, 16)
WITNESS_BYTES = PROOF_BYTES + WORD * (len(POINT_WORDS) + 2 + K)
FORTH = Path(__file__).resolve().parents[1] / "verifier.fth"


@dataclass
class Ops:
    graph: Graph
    forth: ScriptBuilder

    def value(self, value):
        if isinstance(value, bytes):
            return self.graph.define(push(value))
        return self.graph.integer(value) if type(value) is int else value

    def op(self, name, *args):
        return self.graph.define(asm(name), tuple(map(self.value, args)))

    def fragment(self, name, *args, parameters=()):
        bytecode = self.forth.emit(name, b"", *parameters)
        return self.graph.define(bytecode, tuple(map(self.value, args)))

    def cut(self, data, offset, width):
        return self.graph.packet_slice(data, offset, width)

    def concat(self, *parts):
        return reduce(lambda left, right: self.op("OP_CAT", left, right), parts)

    def unsigned(self, data):
        return self.fragment("script-le-unsigned", data)

    def le(self, value, width):
        return self.fragment("halo2-unsigned-le", value, parameters=(width,))


class Lock:
    def __init__(self, profile, *, compact=False):
        self.profile = profile
        self.compact = compact
        self.forth = ScriptBuilder.from_file(FORTH)
        self.graph = Graph(1)
        self.ops = Ops(self.graph, self.forth)
        self.packet, = self.graph.inputs
        self.transcript = Blake2b(self.ops, compact=compact)
        self.checks = []
        self.word = 0
        self.y_index = 0
        self.inverse_index = 0

    def op(self, name, *args):
        return self.ops.op(name, *args)

    def require_equal(self, a, b):
        self.checks.append(self.op("OP_NUMEQUAL", a, b))

    def canonical(self, value, modulus):
        self.checks.append(self.op("OP_LESSTHAN", value, modulus))

    def value_at(self, index):
        return self.ops.cut(self.packet, index * WORD, WORD)

    def next_word(self):
        raw = self.value_at(self.word)
        self.word += 1
        return raw

    def absorb_point(self, x, y):
        self.transcript.absorb(self.ops.concat(b"\x01", x, y), 2 * WORD + 1)

    def read_point(self):
        if self.word != POINT_WORDS[self.y_index]:
            raise ValueError("point order differs from the pinned witness layout")
        encoded = self.ops.unsigned(self.next_word())
        y_bytes = self.value_at(PROOF_BYTES // WORD + self.y_index)
        self.y_index += 1
        y = self.ops.unsigned(y_bytes)
        x = self.op("OP_MOD", encoded, 1 << 255)
        self.checks.append(self.op("OP_0NOTEQUAL", encoded))
        self.canonical(x, P)
        self.canonical(y, P)
        self.require_equal(self.op("OP_DIV", encoded, 1 << 255), self.op("OP_MOD", y, 2))
        x_cubed = self.op("OP_MUL", self.op("OP_MUL", x, x), x)
        self.require_equal(self.op("OP_MOD", self.op("OP_ADD", x_cubed, 5), P),
                           self.op("OP_MOD", self.op("OP_MUL", y, y), P))
        self.absorb_point(self.ops.le(x, WORD), y_bytes)
        return x, y

    def absorb_scalar(self, raw):
        self.transcript.absorb(self.ops.concat(b"\x02", raw), WORD + 1)

    def read_scalar(self):
        raw = self.next_word()
        value = self.ops.unsigned(raw)
        self.canonical(value, R)
        self.absorb_scalar(raw)
        return value

    def squeeze(self):
        self.transcript.absorb(self.ops.value(b"\x00"), 1)

    def challenge(self):
        self.squeeze()
        return self.op("OP_MOD", self.ops.unsigned(self.transcript.digest()), R)

    def mul(self, a, b):
        return self.op("OP_MOD", self.op("OP_MUL", a, b), R)

    def add(self, a, b):
        return self.op("OP_MOD", self.op("OP_ADD", a, b), R)

    def sub(self, a, b):
        return self.op("OP_MOD", self.op("OP_SUB", self.op("OP_ADD", a, R), b), R)

    def inverse(self, denominator):
        value = self.ops.unsigned(self.value_at(PROOF_BYTES // WORD + len(POINT_WORDS) + self.inverse_index))
        self.inverse_index += 1
        self.canonical(value, R)
        self.require_equal(self.mul(denominator, value), 1)
        return value

    def reduce_halo2(self, public):
        profile = self.profile
        instance_c = msm(((public, profile.lagrange_zero), (1, profile.w)))
        if instance_c is None:
            raise ValueError("infinite instance commitment")
        self.absorb_scalar(self.ops.value(le(profile.vk_scalar)))
        self.absorb_point(*(self.ops.value(le(coordinate)) for coordinate in instance_c))
        advice_c = self.read_point()
        for _ in range(3):
            self.squeeze()  # Theta, beta and gamma; the squeeze still absorbs a byte.
        random_c = self.read_point()
        self.squeeze()  # y (one gate)
        h0, h1 = self.read_point(), self.read_point()
        x = self.challenge()
        x2 = self.mul(x, x)
        x4 = self.mul(x2, x2)
        xn = self.mul(x4, x4)
        vanish = self.sub(xn, 1)
        instance, advice, fixed, random = (self.read_scalar() for _ in range(4))
        self.require_equal(self.mul(fixed, self.mul(N, self.sub(x, 1))), vanish)
        self.require_equal(instance, self.mul(public, fixed))
        h = self.mul(self.mul(fixed, self.sub(self.mul(advice, advice), instance)), self.inverse(vanish))

        mix = self.challenge()  # multi-open x1
        self.squeeze()  # multi-open x2 (one query set)
        f_c = self.read_point()
        at = self.challenge()  # multi-open x3
        q_eval = self.read_scalar()
        batch = self.challenge()  # multi-open x4
        q_at_x = reduce(lambda acc, term: self.add(self.mul(acc, mix), term),
                        (instance, advice, fixed, h, random))
        f_eval = self.mul(self.sub(q_eval, q_at_x), self.inverse(self.sub(at, x)))
        value = self.add(self.mul(f_eval, batch), q_eval)

        mix2 = self.mul(mix, mix)
        mix3 = self.mul(mix2, mix)
        mix4 = self.mul(mix2, mix2)
        # Both public instance and fixed commitments use the same Lagrange basis
        # and one unit of blinding. Keep that basis shared in the final MSM.
        lagrange = self.add(self.mul(mix4, public), mix2)
        blind = self.add(mix4, mix2)
        terms = [(lagrange, profile.lagrange_zero), (blind, profile.w), (mix3, advice_c), (mix, h0),
                 (self.mul(mix, xn), h1), (batch, f_c)]
        # The random polynomial commitment has coefficient one in the reduced claim.
        return terms, random_c, at, value

    def open_ipa(self, terms, unit_base, x, evaluation):
        profile = self.profile
        s_c = self.read_point()
        xi, z = self.challenge(), self.challenge()
        terms.extend(((self.sub(0, evaluation), profile.g[0]), (xi, s_c)))
        rounds = []
        for _ in range(K):
            left, right = self.read_point(), self.read_point()
            u = self.challenge()
            rounds.append(u)
            terms.extend(((self.inverse(u), left), (u, right)))

        c, f = self.read_scalar(), self.read_scalar()
        neg_c = self.sub(0, c)
        coefficients = [neg_c]
        b = 1
        for u in reversed(rounds):
            coefficients.extend(self.mul(coefficient, u) for coefficient in coefficients[:])
            b = self.mul(b, self.add(1, self.mul(u, x)))
            x = self.mul(x, x)
        terms.extend(zip(coefficients, profile.g, strict=True))
        terms.extend(((self.mul(self.mul(neg_c, b), z), profile.u), (self.sub(0, f), profile.w)))
        scalars = {}
        for coefficient, base in terms:
            scalars[base] = self.add(scalars[base], coefficient) if base in scalars else coefficient
        windowed = (self.ops.value(value) for (px, py), s in scalars.items() for value in (s, px, py))
        code = msm_fragment(self.forth, len(scalars), unit_term=True, paired_doubles=self.compact)
        self.checks.append(self.graph.define(code, (*unit_base, *windowed)))

    def compile(self, public_raw):
        commitment, unit_base, x, value = self.reduce_halo2(scalar(public_raw))
        self.open_ipa(commitment, unit_base, x, value)
        if (self.word, self.y_index, self.inverse_index) != (PROOF_BYTES // WORD, len(POINT_WORDS), K + 2):
            raise ValueError("compiler did not consume the full fixed-size Halo2 packet")
        predicate = self.graph.emit_assertions(self.checks, compact=True)
        return self.forth.emit("halo2-proof-lock", b"", predicate, WITNESS_BYTES)


@cache
def pick(depth):
    return number(depth) + asm("OP_PICK")


def msm_fragment(forth, count, *, unit_term=False, width=4, paired_doubles=False):
    """Test a Pallas MSM with an optional unit-coefficient point below its windowed terms."""
    radix = 1 << width
    windows = (R.bit_length() + width - 1) // width
    record_size = 1 + 3 * (radix - 1)
    double = forth.emit("halo2-pallas-double", b"")
    mixed_add = forth.emit("halo2-pallas-mixed-add", b"")
    add = forth.emit("halo2-pallas-add", b"")
    lookup = forth.emit("secp-window-pick-variable-point", b"")

    # Expand each (scalar, x, y) into (scalar, P, 2P, ..., 15P).
    # Copy X/Y/Z from beneath the field to make the next working point.
    copy_point = asm("OP_2OVER OP_3 OP_PICK")
    table = bytearray(asm("OP_1") + number(P) + copy_point + double)
    for multiple in range(3, radix):
        table.extend(asm("OP_3 OP_ROLL") + copy_point + pick(3 * multiple) * 2 + mixed_add)
    table.extend(asm("OP_3 OP_ROLL OP_DROP"))
    tables = b"".join((number(i * record_size + 2) + asm("OP_ROLL")) * 3 + table for i in range(count))

    # The mask stays on the altstack. A nonzero digit addresses a triple
    # in the term's table, with one extra slot for the lookup's depth operand.
    addends = bytearray()
    for i in range(count):
        row_depth = i * record_size + 4  # p and the accumulator sit above the table.
        addends.extend(pick(row_depth + record_size - 1)
                       + asm("OP_FROMALTSTACK OP_DUP OP_TOALTSTACK OP_DIV") + number(radix)
                       + asm("OP_MOD OP_IFDUP OP_IF OP_3 OP_MUL")
                       + number(row_depth + 3 * radix) + asm("OP_SWAP OP_SUB")
                       + lookup + add + asm("OP_ENDIF"))
    addends.extend(asm("OP_FROMALTSTACK") + number(radix) + asm("OP_DIV OP_TOALTSTACK"))

    start = number(P) + asm("OP_0 OP_1 OP_0") + number(1 << (width * (windows - 1))) + asm("OP_TOALTSTACK")
    if paired_doubles:
        pair = forth.emit("halo2-pallas-double-pair", b"")
        window_doubles = pair * (width // 2) + double * (width % 2)
    else:
        window_doubles = double * width
    step = window_doubles + addends
    end = asm("OP_FROMALTSTACK OP_DROP")
    if unit_term:
        # Consume the saved affine point and add it once after the last window.
        depth = count * record_size + 5  # table, field, X/Y/Z, and the other coordinate
        end += (number(depth) + asm("OP_ROLL")) * 2 + mixed_add
    unused = count * record_size + 3
    end += (asm("OP_0 OP_NUMEQUAL OP_TOALTSTACK") + asm("OP_2DROP") * (unused // 2)
            + asm("OP_DROP") * (unused % 2) + asm("OP_FROMALTSTACK"))
    return tables + start + bytes(addends) + bytes(step) * (windows - 1) + end


def witness(profile, public_raw, proof):
    """Supply affine y coordinates and checked inverses for a canonical Halo2 proof."""
    if len(proof) != PROOF_BYTES:
        raise ValueError("incorrect Halo2 proof size")
    ys = [point(proof[i*WORD:(i+1)*WORD])[1] for i in POINT_WORDS]
    transcript = Transcript(proof)
    _, at, _, quotient = reduce_halo2(profile, scalar(public_raw), transcript)
    denominators = [pow(quotient.x, N, R) - 1, at - quotient.x]
    transcript.read_point()
    transcript.challenge()
    transcript.challenge()
    for _ in range(K):
        transcript.read_point()
        transcript.read_point()
        denominators.append(transcript.challenge())
    return proof + b"".join(map(le, (*ys, *map(inverse, denominators))))
