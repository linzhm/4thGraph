"""Lower double-scalar multiplication with two fixed P-256 bases."""

from dataclasses import dataclass
from math import ceil

from ecdsa.ellipticcurve import INFINITY as POINT_AT_INFINITY

from fourthgraph.bsv.script import asm, number
from msm_lowering import GENERATOR, INFINITY, ORDER, lookup


@dataclass(frozen=True)
class Comb:
    teeth: int
    signed: bool

    def __post_init__(self):
        if not 2 <= self.teeth <= (4 if self.signed else 3):
            raise ValueError("comb table must fit 128 points")

    @property
    def name(self):
        return f"{'signed' if self.signed else 'unsigned'}-comb-{self.teeth}"

    @property
    def rounds(self):
        return ceil(ORDER.bit_length() / self.teeth)

    @property
    def slots(self):
        return 2 << (2 * self.teeth - self.signed)

    def table(self, public_point):
        columns = tuple(base * (1 << (column * self.rounds))
                        for base in (public_point, GENERATOR) for column in range(self.teeth))
        entries = bytearray()
        has_infinity = False
        for index in range(self.slots // 2):
            point = POINT_AT_INFINITY
            for position, weight in enumerate(reversed(columns)):
                if index & (1 << position):
                    point += weight
                elif self.signed:
                    point += -weight
            if point == POINT_AT_INFINITY:
                # A finite P-256 point cannot have Y=0 because the group has odd order.
                entries.extend(asm("0 0"))
                has_infinity = True
            else:
                entries.extend(number(point.x()) + number(point.y()))
        return bytes(entries), has_infinity

    def digits(self):
        radix = number(1 << self.rounds)
        split = asm("OP_DUP") + radix + asm("OP_MOD OP_SWAP") + radix + asm("OP_DIV")
        prepare = asm("OP_FROMALTSTACK")
        if self.signed:
            # If k'=(k+2^m-1)/2 modulo n, replacing its m bits b by 2b-1
            # represents k modulo n. Complementing all row bits negates that point.
            width = self.rounds * self.teeth
            shift = (2**width - 1) % ORDER
            recode = (number(shift) + asm("OP_ADD") + number(pow(2, -1, ORDER)) + asm("OP_MUL")
                      + number(ORDER) + asm("OP_MOD"))
            prepare += recode
        prepare += split * (self.teeth - 1)
        columns = 2 * self.teeth
        # Rotate each limb through the top, consuming its low bit into the row index.
        step = (number(columns) + asm("OP_ROLL OP_DUP 2 OP_DIV OP_SWAP 2 OP_MOD")
                + asm("OP_ROT OP_DUP OP_ADD OP_ADD"))
        row = asm("0") + step * columns + asm("OP_TOALTSTACK")
        return prepare * 2, row, asm("OP_2DROP") * self.teeth

    def pieces(self, public_point, double, affine):
        table, has_infinity = self.table(public_point)
        split, digit, cleanup = self.digits()
        select = asm("OP_FROMALTSTACK")
        if self.signed:
            select += (asm("OP_DUP") + number(self.slots // 2) + asm("OP_LESSTHAN OP_IF 0 OP_ELSE")
                       + number(self.slots - 1) + asm("OP_SWAP OP_SUB 1 OP_ENDIF OP_TOALTSTACK"))
        select += lookup(self.slots + 2, affine=True, stride=2)
        if self.signed:
            select += asm("OP_FROMALTSTACK OP_IF OP_NEGATE OP_ENDIF")
        select += (asm("OP_IFDUP OP_IF") + affine + asm("OP_ELSE OP_DROP OP_ENDIF")
                   if has_infinity else affine)
        return ((table + split, 1), (digit, self.rounds), (cleanup + INFINITY + select, 1),
                (double + select, self.rounds - 1))
