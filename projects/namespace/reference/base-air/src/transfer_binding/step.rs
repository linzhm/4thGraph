//! Goldilocks-only fixed-source v11 STEP. No host signature verifier.
//! The predecessor is a verifier constant, not a recursively proved receipt.
use super::super::{HASH, IMAGE, KEY, archive, bridge, hash256};
use super::*;
use crate::{CryptographicHasher, Sha256};
use ark_ec::AdditiveGroup;
use ark_ec::{AffineRepr, CurveGroup, PrimeGroup};
use ark_ff::{BigInteger, Field, PrimeField};
use ark_secp256k1::{Affine, Fq, Fr, Projective};
use num_bigint::BigInt;
use p3_field::PrimeField64;
use ripemd::{Digest, Ripemd160};

const PRIOR: &[u8; 191] = include_bytes!("../../../fixtures/claim-v11/settle.bin");
const ENDPOINT: &[u8; 191] = include_bytes!("../../../fixtures/claim-v11/endpoint.bin");
const ROWS: usize = 2048;
const LEASE_ROW: usize = ENDS[2] + 2;
const INPUT: usize = PICK + 256;
const PP: usize = INPUT + 2;
const WORD: usize = 528;
const QUOT: usize = 261;
const CB: usize = 25;
const BIAS_C: i64 = 1 << 24;
const REDUCE: usize = QUOT + 33 * CB;
const EC: usize = 7 * WORD + 16 + 3 * REDUCE;
const SCALARS: usize = 3 * 256;
const W: usize = sha::CORE + WIDTH + SCALARS + EC + 2 + 256;
const FLAGS: usize = FIX + 4;
const PICK: usize = FLAGS + 5;

fn fq(x: Fq) -> BigUint {
    BigUint::from_bytes_le(&x.into_bigint().to_bytes_le())
}
fn constant<E: PrimeCharacteristicRing>(x: Fq) -> Vec<E> {
    limbs(&fq(x)).map(|v| E::from_u64(v as u64)).to_vec()
}
fn key() -> [u8; 33] {
    let mut bytes = [0u8; 33];
    bytes[0] = 2;
    bytes[1..].copy_from_slice(&Affine::generator().x.into_bigint().to_bytes_be());
    bytes
}

// Compile the issuer's exact SETTLE and authorized template, never candidate
// bytes. Reconstruct the fixed parts of ForkID rather than trusting an image.
fn profile() {
    let parent = archive("base");
    let tx = archive("transfer");
    let old = &parent[131381..parent.len() - 4];
    assert_eq!(hash256(&parent), PRIOR[115..147]);
    assert_eq!(Sha256.hash_iter(old.iter().copied()), PRIOR[151..183]);
    assert_eq!(&PRIOR[..8], b"YNSLIN01");
    assert_eq!(&PRIOR[44..76], &old[144..176]);
    assert_eq!(&PRIOR[76..83], b"\x06money.");
    assert_eq!(&PRIOR[77..83], &old[176..182]);
    assert_eq!(&PRIOR[83..115], &old[14..46]);
    assert_eq!(&PRIOR[183..187], &old[98..102]);
    assert_eq!(&PRIOR[187..191], &52500u32.to_le_bytes());
    assert_eq!(&PRIOR[147..151], &[0; 4]);
    assert_eq!(
        &old[46..66],
        &Ripemd160::digest(Sha256.hash_iter(key()))[..]
    );
    assert_eq!(&tx[5..41], &PRIOR[115..151]);
    assert_eq!(&tx[44 + 1..44 + 37], &tx[15499..15535]);
    assert_eq!(tx[83], 1);
    assert_eq!(&tx[104..140], &tx[OUT + 66..OUT + 102]);
    assert_eq!(&old[..46], &tx[OUT..OUT + 46]);
    assert_eq!(&old[66..98], &tx[OUT + 66..OUT + 98]);
    assert_eq!(&old[102..], &tx[OUT + 102..OUT + 15232]);
    assert_eq!(&tx[OUT + 98..OUT + 102], &105000u32.to_le_bytes());
    let mut image = tx[..4].to_vec();
    image.extend(hash256(&[&tx[5..41], &tx[15499..15535]].concat()));
    image.extend(hash256(&[&tx[15495..15499], &tx[15536..15540]].concat()));
    image.extend(&tx[5..41]);
    image.push(253);
    image.extend(15089u16.to_le_bytes());
    image.extend(&old[143..]);
    image.extend(&old[..8]);
    image.extend(&tx[15495..15499]);
    image.extend(hash256(&tx[OUT..tx.len() - 4]));
    image.extend(&tx[tx.len() - 4..]);
    image.extend(65u32.to_le_bytes());
    assert_eq!(image, &tx[IMAGE..IMAGE + 15248]);
}

fn schedule() -> Vec<[F; PP]> {
    profile();
    let mut result = vec![[F::ZERO; PP]; ROWS];
    // First raw transaction block and second ForkID block (offset 68).
    result[super::TX / 64][INPUT] = F::ONE;
    result[super::IMAGE / 64 + 1][INPUT + 1] = F::ONE;
    for (i, row) in fixed().iter().enumerate() {
        result[i][..FIX].copy_from_slice(row);
    }
    let raw = archive("transfer");
    let mut data = raw[OUT..OUT + 15232].to_vec();
    data.push(128);
    data.resize(239 * 64 - 8, 0);
    data.extend((15232u64 * 8).to_be_bytes());
    for (i, row) in result.iter_mut().enumerate() {
        if i >= LEASE_ROW {
            row[..FIX].fill(F::ZERO);
            let n = i - LEASE_ROW;
            row[0] = F::from_bool(n >= 238);
            row[FIX] = F::from_bool(n == 238);
            for j in 0..64 {
                let k = n * 64 + j;
                if (46..66).contains(&k) {
                    row[FIX + 1 + n] = F::ONE;
                    continue;
                }
                row[2 + j] = F::ONE;
                row[66 + j] = F::from_u8(data.get(k).copied().unwrap_or(0));
            }
        }
        if i < 1024 {
            row[FLAGS + i % 4] = F::ONE;
            row[PICK + 255 - i / 4] = F::ONE;
        }
        if i == 1024 {
            row[FLAGS + 4] = F::ONE;
        }
    }
    result
}

// Coefficients in radix 2^16. Rows 0..1023 implement the offset
// simultaneous multiplication zG + rQ - sR. Q=G for this pinned source.
// Row 1024 proves that the auxiliary -R is on y²=x³+7.
fn equations<E: PrimeCharacteristicRing>(v: &[Vec<E>], d: E, g: E, h: E, curve: E) -> [Vec<E>; 3] {
    let [x, y, a, b, l, u, w] = v else {
        unreachable!()
    };
    let gx = constant::<E>(Affine::generator().x);
    let gy = constant::<E>(Affine::generator().y);
    let active = d.clone() + g.clone() + h.clone();
    let mut t = vec![E::ZERO; 33];
    let mut m = t.clone();
    let mut n = t.clone();
    for i in 0..16 {
        let x2 = d.clone() * x[i].clone() + g.clone() * gx[i].clone() + h.clone() * u[i].clone();
        t[i] += g.clone() * (y[i].clone() - gy[i].clone())
            + h.clone() * (y[i].clone() - w[i].clone())
            - curve.clone() * l[i].clone();
        m[i] -= active.clone() * (x[i].clone() + a[i].clone()) + x2;
        n[i] -= active.clone() * (y[i].clone() + b[i].clone());
        for j in 0..16 {
            let k = i + j;
            t[k] += d.clone()
                * (l[i].clone() * y[j].clone() * E::TWO
                    - E::from_u8(3) * x[i].clone() * x[j].clone())
                + l[i].clone()
                    * (g.clone() * (gx[j].clone() - x[j].clone())
                        + h.clone() * (u[j].clone() - x[j].clone()))
                + curve.clone() * u[i].clone() * u[j].clone();
            m[k] += active.clone() * l[i].clone() * l[j].clone()
                + curve.clone() * (l[i].clone() * u[j].clone() - w[i].clone() * w[j].clone());
            n[k] += active.clone() * l[i].clone() * (x[j].clone() - a[j].clone());
        }
    }
    m[0] += curve * E::from_u8(7);
    [t, m, n]
}

// Prove each signed integer polynomial vanishes mod p. Offset the
// quotient by 2^260. Every convolution and carry equation is <2^44
// in absolute value. Thus Goldilocks equality implies integer equality.
fn reduce_advice(row: &mut Vec<F>, poly: &[F]) {
    let coeff = poly
        .iter()
        .map(|v| {
            let n = v.as_canonical_u64();
            if n > F::ORDER_U64 / 2 {
                -((F::ORDER_U64 - n) as i64)
            } else {
                n as i64
            }
        })
        .collect::<Vec<_>>();
    let value = coeff.iter().rev().fold(BigInt::from(0), |a, &c| a * B + c);
    let q = ((value / BigInt::from(modulus())) + (BigInt::from(1) << 260usize))
        .to_biguint()
        .unwrap();
    let mut digits = [0i64; 17];
    for j in 0..QUOT {
        let bit = q.bit(j as u64);
        row.push(F::from_bool(bit));
        digits[j / 16] += (bit as i64) << (j % 16);
    }
    digits[16] -= 16;
    let p = limbs(&modulus());
    let mut c = 0;
    for k in 0..33 {
        c += coeff[k];
        for j in 0..17 {
            if k >= j && k - j < 16 {
                c -= digits[j] * p[k - j];
            }
        }
        c /= B;
        bits(row, c + BIAS_C, CB);
    }
}
fn reduce<T: AirBuilder<F = F>>(b: &mut T, data: &[T::Var], poly: Vec<T::Expr>) {
    let mut q = data[..QUOT]
        .chunks(16)
        .map(|v| unpack(b, v))
        .collect::<Vec<_>>();
    q[16] -= T::Expr::from_u8(16);
    let p = limbs(&modulus());
    let mut c = T::Expr::ZERO;
    for (k, t) in poly.into_iter().enumerate() {
        let mut sum = t + c;
        for j in 0..17 {
            if k >= j && k - j < 16 {
                sum -= q[j].clone() * T::Expr::from_u64(p[k - j] as u64);
            }
        }
        c = unpack(b, &data[QUOT + k * CB..QUOT + (k + 1) * CB]) - T::Expr::from_u64(BIAS_C as u64);
        b.assert_eq(sum, c.clone() * T::Expr::from_u64(B as u64));
    }
    b.assert_zero(c);
}
fn word_advice(row: &mut Vec<F>, x: Fq) -> Vec<F> {
    let v = limbs(&fq(x));
    for limb in v {
        bits(row, limb, 16);
    }
    let mut c = 0;
    for i in 0..16 {
        let sum = v[i]
            + c
            + match i {
                0 => 977,
                2 => 1,
                _ => 0,
            };
        bits(row, sum % B, 16);
        c = sum / B;
        bits(row, c, 1);
    }
    v.map(|n| F::from_u64(n as u64)).to_vec()
}
fn word<T: AirBuilder<F = F>>(b: &mut T, data: &[T::Var]) -> Vec<T::Expr> {
    let mut c = T::Expr::ZERO;
    (0..16)
        .map(|i| {
            let x = unpack(b, &data[16 * i..16 * i + 16]);
            let r = &data[256 + 17 * i..];
            let rem = unpack(b, &r[..16]);
            let carry = unpack(b, &r[16..17]);
            b.assert_eq(
                x.clone()
                    + c.clone()
                    + T::Expr::from_u64(match i {
                        0 => 977,
                        2 => 1,
                        _ => 0,
                    }),
                rem + carry.clone() * T::Expr::from_u64(65536),
            );
            if i == 15 {
                b.assert_zero(carry.clone());
            }
            c = carry;
            x
        })
        .collect()
}
fn seed() -> Affine {
    (Projective::generator() * Fr::from(17u64)).into_affine()
}
fn target() -> Affine {
    static END: std::sync::OnceLock<Affine> = std::sync::OnceLock::new();
    *END.get_or_init(|| (seed() * Fr::from(2u64).pow([256u64])).into_affine())
}
fn half() -> [u8; 32] {
    let mut n = Fr::MODULUS;
    n.div2();
    n.to_bytes_le().try_into().unwrap()
}
fn scalar_advice(v: &[u8]) -> Vec<F> {
    let mut row = Vec::new();
    for s in [220, 121, 155] {
        for &byte in v[s..s + 32].iter().rev() {
            bits(&mut row, byte.into(), 8);
        }
    }
    row
}
fn negative_r(v: &[u8]) -> Affine {
    let r = Fr::from_be_bytes_mod_order(&v[121..153]);
    let s = Fr::from_be_bytes_mod_order(&v[155..187]);
    let z = Fr::from_be_bytes_mod_order(&v[220..252]);
    let p = (Projective::generator() * (-(z + r) * s.inverse().unwrap_or_default())).into_affine();
    if p.is_zero() { seed() } else { p }
}
fn advice(row: &mut Vec<F>, i: usize, v: &[u8], acc: Affine, r: Affine) -> Affine {
    use p3_field::Field as GoldField;
    let d = i < 1024 && i % 4 == 0;
    let curve = i == 1024;
    let scalars = scalar_advice(v);
    let active = i < 1024 && !d && scalars[(i % 4 - 1) * 256 + 255 - i / 4] == F::ONE;
    let g = active && i % 4 != 3;
    let h = active && i % 4 == 3;
    let operand = if h { r } else { Affine::generator() };
    let lambda = if d {
        Fq::from(3u64) * acc.x.square() / (acc.y + acc.y)
    } else if active {
        (operand.y - acc.y) * (operand.x - acc.x).inverse().unwrap_or_default()
    } else if curve {
        r.x.square()
    } else {
        Fq::ZERO
    };
    let next = if d || active {
        let x = lambda.square() - acc.x - if d { acc.x } else { operand.x };
        Affine::new_unchecked(x, lambda * (acc.x - x) - acc.y)
    } else {
        acc
    };
    row.extend(scalars);
    let words = [acc.x, acc.y, next.x, next.y, lambda, r.x, r.y].map(|x| word_advice(row, x));
    // Supply a linear combination witnessing nonzero denominator.
    let mut inverse = [F::ZERO; 16];
    if active || d {
        let other = limbs(&fq(operand.x));
        for j in 0..16 {
            let delta = if d {
                words[1][j]
            } else {
                words[0][j] - F::from_u64(other[j] as u64)
            };
            if delta != F::ZERO {
                inverse[j] = delta.inverse();
                break;
            }
        }
    }
    row.extend(inverse);
    for poly in equations(
        &words,
        F::from_bool(d),
        F::from_bool(g),
        F::from_bool(h),
        F::from_bool(curve),
    ) {
        reduce_advice(row, &poly);
    }
    for j in [121, 155] {
        row.push(F::from_u8(v[j]).try_inverse().unwrap_or_default());
    }
    let mut c = 0;
    for j in 0..256 {
        let n = (half()[j / 8] >> (j % 8)) & 1;
        let bit = (v[186 - j / 8] >> (j % 8)) & 1;
        c = (c + bit + 1 - n) / 2;
        row.push(F::from_u8(c));
    }
    next
}
fn ec<T: AirBuilder<F = F>>(
    b: &mut T,
    reg: &[T::Var],
    data: &[T::Var],
    next: &[T::Var],
    fixed: &[T::Var],
) {
    let scalar = &data[..SCALARS];
    for (k, start) in [220, 121, 155].into_iter().enumerate() {
        for j in 0..32 {
            let at = k * 256 + 8 * j;
            let value = unpack(b, &scalar[at..at + 8]);
            b.assert_eq(reg[start + 31 - j], value);
        }
    }
    for (j, x) in [
        (0, 48),
        (1, 68),
        (2, 2),
        (3, 32),
        (36, 2),
        (37, 32),
        (70, 65),
    ] {
        b.assert_eq(reg[117 + j], T::Expr::from_u8(x));
    }
    let tail = &data[SCALARS + EC..];
    for (j, offset) in [121, 155].into_iter().enumerate() {
        b.assert_zero(scalar[(j + 2) * 256 - 1]);
        b.assert_one(reg[offset] * tail[j]);
    }
    let mut c = T::Expr::ZERO;
    let limit = half();
    for j in 0..256 {
        let bit = T::Expr::from_u8(1 - ((limit[j / 8] >> (j % 8)) & 1));
        let carry: T::Expr = tail[2 + j].into();
        b.assert_bool(carry.clone());
        b.assert_bool(c + bit + scalar[512 + j] - carry.clone().double());
        c = carry;
    }
    b.assert_zero(c);
    let flag = |j: usize| -> T::Expr { fixed[FLAGS + j].into() };
    let select = |k: usize| -> T::Expr {
        (0..256).fold(T::Expr::ZERO, |s, j| {
            s + fixed[PICK + j] * scalar[256 * k + j]
        })
    };
    let d = flag(0);
    let g = flag(1) * select(0) + flag(2) * select(1);
    let h = flag(3) * select(2);
    let active = d.clone() + g.clone() + h.clone();
    let a = &data[SCALARS..];
    let w = (0..7).map(|j| word(b, &a[j * WORD..])).collect::<Vec<_>>();
    let mut nz = T::Expr::ZERO;
    let gx = constant::<T::Expr>(Affine::generator().x);
    for j in 0..16 {
        let delta = d.clone() * w[1][j].clone()
            + g.clone() * (w[0][j].clone() - gx[j].clone())
            + h.clone() * (w[0][j].clone() - w[5][j].clone());
        nz += delta * a[7 * WORD + j];
        // r is a positive 32-byte integer, hence larger than p-n.
        // Therefore x(R)=r is the only possible lift of r below p.
        b.assert_eq(
            w[5][j].clone(),
            reg[152 - 2 * j] + reg[151 - 2 * j] * T::Expr::from_u64(256),
        );
    }
    b.assert_eq(nz, active.clone());
    for (k, (start, end)) in [(seed().x, target().x), (seed().y, target().y)]
        .into_iter()
        .enumerate()
    {
        let first = constant::<T::Expr>(start);
        let last = constant::<T::Expr>(end);
        for j in 0..16 {
            b.when_first_row()
                .assert_eq(w[k][j].clone(), first[j].clone());
            b.when_last_row()
                .assert_eq(w[k + 2][j].clone(), last[j].clone());
            b.when(T::Expr::ONE - active.clone())
                .assert_eq(w[k][j].clone(), w[k + 2][j].clone());
        }
        for j in 0..256 {
            b.when_transition()
                .assert_eq(a[(k + 2) * WORD + j], next[SCALARS + k * WORD + j]);
            b.when_transition()
                .assert_eq(a[(k + 5) * WORD + j], next[SCALARS + (k + 5) * WORD + j]);
        }
    }
    for (i, poly) in equations(&w, d, g, h, flag(4)).into_iter().enumerate() {
        reduce(b, &a[7 * WORD + 16 + i * REDUCE..], poly);
    }
}
struct Step;
impl BaseAir<F> for Step {
    fn width(&self) -> usize {
        W + 1
    }
    fn num_public_values(&self) -> usize {
        382
    }
    fn preprocessed_trace(&self) -> Option<p3_matrix::dense::RowMajorMatrix<F>> {
        Some(p3_matrix::dense::RowMajorMatrix::new(
            schedule().into_iter().flatten().collect(),
            PP,
        ))
    }
}
fn owner() -> [u8; 20] {
    Ripemd160::digest(Sha256.hash_iter(key())).into()
}
impl<T: AirBuilder<F = F>> Air<T> for Step {
    fn eval(&self, b: &mut T) {
        let main = b.main();
        let row = main.current_slice();
        let next = main.next_slice();
        let fixed = b.preprocessed().current_slice().to_vec();
        let pair = b.public_values().to_vec();
        let (public, prior) = pair.split_at(191);
        // Explicit join to the archived BASE, including state and term.
        for (v, byte) in prior.iter().zip(PRIOR) {
            b.when_first_row().assert_eq(*v, T::Expr::from_u8(*byte));
        }
        for j in 0..36 {
            b.when(fixed[INPUT]).assert_eq(row[5 + j], prior[115 + j]);
            b.when(fixed[INPUT + 1])
                .assert_eq(row[4 + j], prior[115 + j]);
        }
        let reg = &row[sha::CORE..sha::CORE + WIDTH];
        hash_gates(b, row, next, &fixed, reg);
        for j in 0..WIDTH {
            b.when_transition().assert_eq(reg[j], next[sha::CORE + j]);
        }
        for (j, v) in key().into_iter().enumerate() {
            b.assert_eq(reg[52 + j], T::Expr::from_u8(v));
        }
        for (j, v) in Affine::generator()
            .x
            .square()
            .into_bigint()
            .to_bytes_be()
            .into_iter()
            .enumerate()
        {
            b.assert_eq(reg[85 + j], T::Expr::from_u8(v));
        }
        let mut different = T::Expr::ZERO;
        let old = owner();
        for j in 0..20 {
            b.when(fixed[FIX + 1 + (j + 46) / 64])
                .assert_eq(row[(46 + j) % 64], reg[j]);
            let value: T::Expr = reg[j].into();
            different += (value - T::Expr::from_u8(old[j])).square();
        }
        b.assert_one(different * row[W]);
        for i in 0..115 {
            b.when_first_row()
                .assert_eq(public[i], T::Expr::from_u8(PRIOR[i]));
        }
        for j in 0..32 {
            b.when_first_row().assert_eq(public[115 + j], reg[188 + j]);
            b.when(fixed[FIX]).assert_eq(public[151 + j], row[64 + j]);
        }
        for (i, x) in [(147, 0u32), (183, 52500), (187, 105000)] {
            for (j, v) in x.to_le_bytes().into_iter().enumerate() {
                b.when_first_row()
                    .assert_eq(public[i + j], T::Expr::from_u8(v));
            }
        }
        ec(
            b,
            reg,
            &row[sha::CORE + WIDTH..],
            &next[sha::CORE + WIDTH..],
            &fixed,
        );
    }
}

#[derive(Clone, Copy, PartialEq)]
enum Fault {
    None,
    Carry,
    OppositeR,
    OffCurve,
    StaleR,
}
fn evaluate(raw: &[u8], endpoint: &[u8; 191], fault: Fault) -> usize {
    replay(raw, endpoint, fault, |_| {})
}
fn replay(raw: &[u8], endpoint: &[u8; 191], fault: Fault, mut collect: impl FnMut(&[F])) -> usize {
    use p3_field::Field as GoldField;
    let fixed = schedule();
    let mut data = padded(raw);
    data.truncate(LEASE_ROW * 64);
    data.extend(&raw[OUT..OUT + 15232]);
    data.push(128);
    data.resize((LEASE_ROW + 239) * 64 - 8, 0);
    data.extend((15232u64 * 8).to_be_bytes());
    data.resize(ROWS * 64, 0);
    let v = bridge(raw).0;
    let public = pair_values(endpoint, PRIOR);
    let mut acc = seed();
    let mut r = negative_r(&v);
    match fault {
        Fault::OppositeR => r = -r,
        Fault::OffCurve => r.y += Fq::from(1u64),
        Fault::StaleR => r = negative_r(&bridge(&archive("transfer")).0),
        _ => (),
    }
    let mut state = IV;
    let mut prev = Vec::new();
    let mut row = Vec::new();
    let diff = owner()
        .into_iter()
        .enumerate()
        .map(|(j, x)| (F::from_u8(x) - F::from_u8(v[j])).square())
        .sum::<F>();
    let mut errors = 0;
    for i in 0..=ROWS {
        if i < ROWS {
            state = sha::compress(&mut row, &data[i * 64..i * 64 + 64], state);
            if ENDS.contains(&i) {
                for (j, x) in state.into_iter().flat_map(u32::to_be_bytes).enumerate() {
                    data[(i + 1) * 64 + j] = x;
                }
            }
            if fixed[i][0] == F::ONE {
                state = IV;
            }
            row.extend(v.map(F::from_u8));
            acc = advice(&mut row, i, &v, acc, r);
            row.push(diff.try_inverse().unwrap_or_default());
            assert_eq!(row.len(), Step.width());
            if fault == Fault::Carry && i == 11 {
                row[sha::CORE + WIDTH + SCALARS + 7 * WORD + 16 + QUOT] += F::ONE;
            }
            collect(&row);
        }
        if i > 0 {
            let mut b = DebugConstraintBuilder::<F>::new(
                i - 1,
                ViewPair::new(
                    RowMajorMatrixView::new_row(&prev),
                    RowMajorMatrixView::new_row(&row),
                ),
                ViewPair::new(
                    RowMajorMatrixView::new_row(&fixed[i - 1]),
                    RowMajorMatrixView::new_row(&fixed[i % ROWS]),
                ),
                &public,
                F::from_bool(i == 1),
                F::from_bool(i == ROWS),
                F::from_bool(i != ROWS),
            );
            Step.eval(&mut b);
            errors += b.failures().len();
        }
        std::mem::swap(&mut prev, &mut row);
    }
    errors
}

#[test]
fn signed_transfer() {
    let raw = archive("transfer");
    let layout = p3_air::AirLayout {
        preprocessed_width: PP,
        main_width: Step.width(),
        num_public_values: 191,
        ..Default::default()
    };
    let degree = p3_air::get_max_constraint_degree::<F, _>(&Step, layout);
    println!("symbolic STEP degree {degree}");
    let bad = evaluate(&raw, ENDPOINT, Fault::None);
    println!(
        "archived STEP rows={ROWS} width={} fixed={PP} failed={bad}",
        Step.width()
    );
    assert_eq!(bad, 0);

    let reject = |label: &str, candidate: &[u8], endpoint: &[u8; 191], fault: Fault| {
        let failed = evaluate(candidate, endpoint, fault);
        assert!(failed > 0, "accepted {label}");
        println!("rejected {label} ({failed} constraints)");
    };
    // Give changed spends fresh endpoint commitments. The original
    // transaction ID and TxOut digest are never pinned by the AIR.
    let rebound = |candidate: &[u8]| {
        let mut e = *ENDPOINT;
        e[115..147].copy_from_slice(&hash256(candidate));
        e[151..183].copy_from_slice(&Sha256.hash_iter(candidate[OUT..OUT + 15232].iter().copied()));
        e
    };
    // Cross-check the exact five complete spends from check_v11_matrix.py --step-only.
    let matched = |candidate: &[u8], expected: &str| {
        let id = hash256(candidate)
            .iter()
            .rev()
            .map(|x| format!("{x:02x}"))
            .collect::<String>();
        assert_eq!(id, expected);
    };
    let mut buyer = raw.clone();
    buyer[OUT + 46] ^= 1;
    buyer[84] ^= 1;
    let outputs = hash256(&buyer[OUT..buyer.len() - 4]);
    buyer[HASH..HASH + 32].copy_from_slice(&outputs);
    matched(
        &buyer,
        "f9672e158e98b48f9995f78eb93df39eb06cbb57278d5d1e1654869989f84d61",
    );
    reject(
        "buyer, fresh image, txid, state and R",
        &buyer,
        &rebound(&buyer),
        Fault::None,
    );
    reject("buyer, original R", &buyer, &rebound(&buyer), Fault::StaleR);
    let mut disconnected = raw.clone();
    let mut copy = archive("base");
    let at = copy.len() - 4;
    copy[at..].copy_from_slice(&114u32.to_le_bytes());
    let copied_txid = hash256(&copy);
    disconnected[5..37].copy_from_slice(&copied_txid);
    disconnected[IMAGE + 68..IMAGE + 100].copy_from_slice(&copied_txid);
    let prevouts = hash256(&[&disconnected[5..41], &disconnected[15499..15535]].concat());
    disconnected[IMAGE + 4..IMAGE + 36].copy_from_slice(&prevouts);
    matched(
        &disconnected,
        "93b25f4203e97e805baf222d4736c628ec68b77aa4b4fbdb43cbdf4212579d33",
    );
    reject(
        "foreign prior with refreshed hashPrevouts",
        &disconnected,
        &rebound(&disconnected),
        Fault::None,
    );
    for (label, offset, expected) in [
        (
            "opposite SEC1 key",
            KEY,
            "1516143afec82ba3a7e2520c1cbbcd57bed8398a6867a488026015b533673ccd",
        ),
        (
            "changed signature",
            KEY + 33 + 69,
            "7ec57f22649240f71e88d9d92a4b37e501d7b2b766281c272544c307cb591c6f",
        ),
        (
            "redirected payment",
            OUT + 15232 + 15,
            "4821ea04a0eff1725a7417f019b1bdb07fbb981e7670ea879690798812327305",
        ),
    ] {
        let mut changed = raw.clone();
        changed[offset] ^= 1;
        let outputs = hash256(&changed[OUT..changed.len() - 4]);
        changed[HASH..HASH + 32].copy_from_slice(&outputs);
        matched(&changed, expected);
        reject(label, &changed, &rebound(&changed), Fault::None);
    }
    for (label, at) in [
        ("root", 8),
        ("name", 77),
        ("round", 83),
        ("txid", 115),
        ("slot", 147),
        ("state", 151),
        ("term", 187),
    ] {
        let mut e = *ENDPOINT;
        e[at] ^= 1;
        reject(label, &raw, &e, Fault::None);
    }
    for (label, fault) in [
        ("carry", Fault::Carry),
        ("opposite R", Fault::OppositeR),
        ("off-curve R", Fault::OffCurve),
    ] {
        reject(label, &raw, ENDPOINT, fault);
    }
}

#[path = "proof.rs"]
mod proof;

fn pair_values(endpoint: &[u8; 191], prior: &[u8; 191]) -> Vec<F> {
    endpoint
        .iter()
        .chain(prior)
        .copied()
        .map(F::from_u8)
        .collect()
}
