//! Goldilocks side of the fixed v11 binding. One fixed-layout transaction,
//! variable buyer. Public cells are individual bytes, never reduced 256-bit words.
use super::{Bridge, OUT, WIDTH};
use crate::{
    Air, AirBuilder, BaseAir, DebugConstraintBuilder, F, PrimeCharacteristicRing,
    RowMajorMatrixView, ViewPair, WindowAccess, sha,
};
use num_bigint::BigUint;
use p3_sha256::H256_256 as IV;

const B: i64 = 65536;
const BIAS: i64 = 1 << 21;
fn modulus() -> BigUint {
    (BigUint::from(1u8) << 256usize) - BigUint::from(4294968273u64)
}
fn limbs(x: &BigUint) -> [i64; 16] {
    let mut bytes = x.to_bytes_le();
    assert!(bytes.len() <= 32);
    bytes.resize(32, 0);
    std::array::from_fn(|i| bytes[2 * i] as i64 + 256 * bytes[2 * i + 1] as i64)
}
fn bits(row: &mut Vec<F>, v: i64, n: usize) {
    assert!((0..1i64 << n).contains(&v));
    row.extend((0..n).map(|i| F::from_bool(v >> i & 1 != 0)));
}
fn square_advice(key: &[u8]) -> Vec<F> {
    let x = BigUint::from_bytes_be(key);
    let p = modulus();
    // Invalid inputs may overflow the quotient allocation. Supply low
    // limbs so range/carry constraints reject them without host panics.
    let q = (&x * &x / &p) % (BigUint::from(1u8) << 256usize);
    let r = &x * &x % &p;
    let [x, q, r, p] = [x, q, r, p].map(|v| limbs(&v));
    let mut row = vec![];
    for v in [x, r, q] {
        for limb in v {
            bits(&mut row, limb, 16);
        }
        let mut c = 0;
        for i in 0..16 {
            let t = v[i]
                + c
                + match i {
                    0 => 977,
                    2 => 1,
                    _ => 0,
                };
            bits(&mut row, t % B, 16);
            c = t / B;
            bits(&mut row, c, 1);
        }
    }
    let mut c = 0;
    for k in 0..32 {
        for i in 0..16 {
            if k >= i && k - i < 16 {
                c += x[i] * x[k - i] - q[i] * p[k - i];
            }
        }
        if k < 16 {
            c -= r[k];
        }
        assert_eq!(c % B, 0);
        c /= B;
        bits(&mut row, c + BIAS, 22);
    }

    row
}
const MUL: usize = 3 * 16 * 33 + 32 * 22;
fn unpack<T: AirBuilder<F = F>>(b: &mut T, v: &[T::Var]) -> T::Expr {
    v.iter().rev().fold(T::Expr::ZERO, |a, &x| {
        b.assert_bool(x);
        a.double() + x.into()
    })
}
fn square<T: AirBuilder<F = F>>(b: &mut T, row: &[T::Var], public: &[T::PublicVar]) {
    let num = |x: i64| T::Expr::from_u64(x as u64);
    let radix = num(B);
    let mut nums = Vec::new();
    for (j, offset) in [53, 85, 0].into_iter().enumerate() {
        let data = &row[j * 528..];
        let mut v = Vec::new();
        let mut c = T::Expr::ZERO;
        for i in 0..16 {
            let word = &data[i * 16..i * 16 + 16];
            let lo = unpack(b, &word[..8]);
            let hi = unpack(b, &word[8..]);
            if j != 2 {
                b.assert_eq(public[offset + 31 - 2 * i], lo.clone());
                b.assert_eq(public[offset + 30 - 2 * i], hi.clone());
            }
            let x = lo + num(256) * hi;
            // x < p iff x + 2^32 + 977 has no 257th bit.
            let sum = &data[256 + i * 17..];
            let next = unpack(b, &sum[16..17]);
            let rem = unpack(b, &sum[..16]);
            b.assert_eq(
                x.clone()
                    + c
                    + num(match i {
                        0 => 977,
                        2 => 1,
                        _ => 0,
                    }),
                rem + radix.clone() * next.clone(),
            );
            c = next;
            v.push(x);
        }
        b.assert_zero(c);
        nums.push(v);
    }
    let p = limbs(&modulus());
    let mut c = T::Expr::ZERO;
    // 16 products per diagonal. With biased 22-bit carries both
    // sides are bounded by 2^39, well below the Goldilocks modulus.
    for k in 0..32 {
        let mut t = c;
        for i in 0..16 {
            if k >= i && k - i < 16 {
                t = t + nums[0][i].clone() * nums[0][k - i].clone()
                    - nums[2][i].clone() * num(p[k - i]);
            }
        }
        if k < 16 {
            t -= nums[1][k].clone();
        }
        c = unpack(b, &row[1584 + k * 22..1584 + (k + 1) * 22]) - num(BIAS);
        b.assert_eq(t, radix.clone() * c.clone());
    }
    b.assert_zero(c);
}

const HEIGHT: usize = 1024;
const FIX: usize = 133 + 3 * 7;
struct OutputAir;
// First hash and second hash rows. Unused tail rows have fixed zero
// input and fresh IV. Public bytes are shared across all occurrences.
const ENDS: [usize; 3] = [240, 242 + 484 - 1, 242 + 485 + 239 - 1];
const TX: usize = 242 * 64;
const IMAGE: usize = (242 + 485) * 64;
// (absolute position in padded schedule, length, component byte index)
const COPIES: [(usize, usize, usize); 7] = [
    (46, 20, 0),
    (TX + OUT + 46, 20, 0),
    (TX + 44 + 40, 20, 0),
    (TX + super::KEY, 33, 52),
    (TX + super::KEY + 33, 71, 117),
    (TX + super::HASH, 32, 20),
    (IMAGE + 15248 - 40, 32, 20),
];
fn padded(raw: &[u8]) -> Vec<u8> {
    let mut data = Vec::new();
    for (msg, end) in [
        (&raw[OUT..raw.len() - 4], ENDS[0]),
        (raw, ENDS[1]),
        (&raw[super::IMAGE..super::IMAGE + 15248], ENDS[2]),
    ] {
        data.extend(msg);
        data.push(128);
        assert!(data.len() + 8 <= (end + 1) * 64);
        data.resize((end + 1) * 64 - 8, 0);
        data.extend((msg.len() as u64 * 8).to_be_bytes());
        data.resize((end + 1) * 64 + 32, 0);
        data.push(128);
        data.resize((end + 2) * 64 - 8, 0);
        data.extend(256u64.to_be_bytes());
    }
    data.resize(HEIGHT * 64, 0);
    data
}
fn fixed() -> Vec<[F; FIX]> {
    let data = padded(&super::archive("transfer"));
    let mut rows = vec![[F::ZERO; FIX]; HEIGHT];
    for (i, f) in rows.iter_mut().enumerate() {
        f[1] = F::from_bool(ENDS.contains(&i));
        f[0] = F::from_bool(i >= ENDS[2] || ENDS.iter().any(|&end| i == end || i == end + 1));
        for (a, end) in ENDS.iter().enumerate() {
            f[130 + a] = F::from_bool(i == end + 1);
        }
        for j in 0..64 {
            if j < 32 && ENDS.iter().any(|&end| i == end + 1) {
                continue;
            }
            f[2 + j] = F::ONE;
            f[66 + j] = F::from_u8(data[i * 64 + j]);
        }
    }
    for (g, (start, len, _)) in COPIES.into_iter().enumerate() {
        for k in start..start + len {
            let f = &mut rows[k / 64];
            f[2 + k % 64] = F::ZERO;
            f[66 + k % 64] = F::ZERO;
            f[133 + 3 * g + k / 64 - start / 64] = F::ONE;
        }
    }
    rows
}
impl BaseAir<F> for OutputAir {
    fn width(&self) -> usize {
        sha::CORE + MUL
    }
    fn num_public_values(&self) -> usize {
        WIDTH
    }
    fn preprocessed_trace(&self) -> Option<p3_matrix::dense::RowMajorMatrix<F>> {
        Some(p3_matrix::dense::RowMajorMatrix::new(
            fixed().into_iter().flatten().collect(),
            FIX,
        ))
    }
}
impl<T: AirBuilder<F = F>> Air<T> for OutputAir {
    fn eval(&self, b: &mut T) {
        let main = b.main();
        let row = main.current_slice();
        let next = main.next_slice();
        let fixed = b.preprocessed().current_slice().to_vec();
        let public = b.public_values().to_vec();
        hash_gates(b, row, next, &fixed, &public);
        b.when_first_row()
            .assert_bool(Into::<T::Expr>::into(public[52]) - T::Expr::from_u8(2));
        square(b, &row[sha::CORE..], &public);
    }
}
pub(super) fn verify(raw: &[u8], bridge: &Bridge, tamper: Option<usize>) -> usize {
    let f = fixed();
    let pi = bridge.0.map(F::from_u8);
    let mut square = square_advice(&bridge.0[53..85]);
    if let Some(j) = tamper {
        square[j] = F::ONE - square[j];
    }
    let mut data = padded(raw);
    let mut state = IV;
    let mut prev = Vec::new();
    let mut row = Vec::new();
    let mut errors = 0;
    for i in 0..=HEIGHT {
        if i < HEIGHT {
            state = sha::compress(&mut row, &data[i * 64..i * 64 + 64], state);
            row.extend_from_slice(&square);
            if ENDS.contains(&i) {
                for (k, v) in state.into_iter().flat_map(u32::to_be_bytes).enumerate() {
                    data[(i + 1) * 64 + k] = v;
                }
            }
            if f[i][0] == F::ONE {
                state = IV;
            }
        }
        if i > 0 {
            let mut builder = DebugConstraintBuilder::<F>::new(
                i - 1,
                ViewPair::new(
                    RowMajorMatrixView::new_row(&prev),
                    RowMajorMatrixView::new_row(&row),
                ),
                ViewPair::new(
                    RowMajorMatrixView::new_row(&f[i - 1]),
                    RowMajorMatrixView::new_row(&f[i % HEIGHT]),
                ),
                &pi,
                F::from_bool(i == 1),
                F::from_bool(i == HEIGHT),
                F::from_bool(i != HEIGHT),
            );
            OutputAir.eval(&mut builder);
            errors += builder.failures().len();
        }
        std::mem::swap(&mut prev, &mut row);
    }
    errors
}

#[path = "step.rs"]
mod step;

fn hash_gates<T: AirBuilder<F = F>, P: Copy + Into<T::Expr>>(
    b: &mut T,
    row: &[T::Var],
    next: &[T::Var],
    fixed: &[T::Var],
    public: &[P],
) {
    let state = sha::compression(b, row, &fixed);
    let reset: T::Expr = fixed[0].into();
    for (i, x) in state.into_iter().flatten().enumerate() {
        let iv = T::Expr::from_bool(IV[i / 32] >> (i % 32) & 1 != 0);
        b.when_transition()
            .assert_eq(next[96 + i], x.clone() + reset.clone() * (iv - x));
    }
    for j in 0..32 {
        b.when(fixed[1]).assert_eq(row[64 + j], next[j]);
        for (gate, offset) in [(130, 20), (131, 188), (132, 220)] {
            b.when(fixed[gate])
                .assert_eq(row[64 + j], public[offset + j]);
        }
    }
    for (g, (start, len, dst)) in COPIES.into_iter().enumerate() {
        for j in 0..len {
            let k = start % 64 + j;
            b.when(fixed[133 + 3 * g + k / 64])
                .assert_eq(row[k % 64], public[dst + j]);
        }
    }
}
