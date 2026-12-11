//! Interleaved window non-adjacent form over checked guest EC operations.

use k256::{AffinePoint, Scalar, elliptic_curve::sec1::ToEncodedPoint};
use risc0_bigint2::ec::{AffinePoint as EcPoint, Secp256k1Curve};

use super::{SEATS, TERM_COUNT, Term};

type Point = EcPoint<8, Secp256k1Curve>;
const WINDOW: usize = 4;
const ODD_MULTIPLES: usize = 1 << (WINDOW - 2);
const SCALAR_BITS: usize = 256;
const RADIX: u32 = 1 << WINDOW;
const PRIME: [u32; 8] = [
    0xfffffc2f, 0xfffffffe, 0xffffffff, 0xffffffff, 0xffffffff, 0xffffffff, 0xffffffff, 0xffffffff,
];

fn words(be: &[u8]) -> [u32; 8] {
    core::array::from_fn(|i| u32::from_be_bytes(be[(7 - i) * 4..(8 - i) * 4].try_into().unwrap()))
}

fn vm_point(point: AffinePoint) -> Point {
    let encoded = point.to_encoded_point(false);
    Point::new_unchecked(words(encoded.x().unwrap()), words(encoded.y().unwrap()))
}

fn negate(point: &Point) -> Point {
    let Some([x, y]) = point.as_u32s() else {
        return Point::IDENTITY;
    };
    // Finite points of secp256k1 cannot have y == 0 (prime-order group).
    let mut negative = [0; 8];
    let mut borrow = false;
    for i in 0..8 {
        let (value, first) = PRIME[i].overflowing_sub(y[i]);
        let (value, second) = value.overflowing_sub(u32::from(borrow));
        negative[i] = value;
        borrow = first || second;
    }
    Point::new_unchecked(*x, negative)
}

fn signed_digits(scalar: &Scalar) -> [i8; SCALAR_BITS + 1] {
    let mut words_padded = [0; 9];
    words_padded[..8].copy_from_slice(&words(&scalar.to_bytes()));
    let mut digits = [0; SCALAR_BITS + 1];
    let mut pos = 0;
    let mut carry = 0;
    while pos < digits.len() {
        let word = pos / 32;
        let shift = pos % 32;
        let current = words_padded[word] >> shift;
        if (current & 1) == carry {
            pos += 1;
            continue;
        }
        let upper = if shift > 32 - WINDOW {
            words_padded[word + 1] << (32 - shift)
        } else {
            0
        };
        let value = ((current | upper) & (RADIX - 1)) + carry;
        carry = u32::from(value >= RADIX / 2);
        digits[pos] = (value as i32 - (carry * RADIX) as i32) as i8;
        pos += WINDOW;
    }
    digits
}

pub(super) fn batch_is_identity(terms: &[Term; TERM_COUNT]) -> bool {
    let mut tables = [[Point::IDENTITY; ODD_MULTIPLES]; TERM_COUNT];
    let mut digits = [[0; SCALAR_BITS + 1]; TERM_COUNT];
    for ((point, scalar), (table, digits)) in terms.iter().zip(tables.iter_mut().zip(&mut digits)) {
        let base = vm_point(*point);
        table[0] = base;
        let mut twice = Point::IDENTITY;
        base.double(&mut twice);
        for i in 1..table.len() {
            let (earlier, remaining) = table.split_at_mut(i);
            earlier[i - 1].add(&twice, &mut remaining[0]);
        }
        *digits = signed_digits(scalar);
    }

    let mut first = Point::IDENTITY;
    let mut second = Point::IDENTITY;
    let (mut sum, mut scratch) = (&mut first, &mut second);
    for pos in (0..=SCALAR_BITS).rev() {
        sum.double(scratch);
        core::mem::swap(&mut sum, &mut scratch);
        for (table, digits) in tables.iter().zip(&digits) {
            let digit = digits[pos];
            if digit != 0 {
                let point = &table[(digit.unsigned_abs() as usize) / 2];
                if digit < 0 {
                    sum.add(&negate(point), scratch);
                } else {
                    sum.add(point, scratch);
                }
                core::mem::swap(&mut sum, &mut scratch);
            }
        }
    }
    sum.is_identity()
}

pub(super) fn ciphertext_matches(
    card: AffinePoint,
    tokens: &[AffinePoint; SEATS],
    c2: AffinePoint,
) -> bool {
    let mut first = vm_point(card);
    let mut second = Point::IDENTITY;
    let (mut sum, mut scratch) = (&mut first, &mut second);
    for &token in tokens {
        sum.add(&vm_point(token), scratch);
        core::mem::swap(&mut sum, &mut scratch);
    }
    sum.as_u32s() == vm_point(c2).as_u32s()
}
