//! Test-only secp256k1 R1CS component. No host signature verification flag.
//! The enclosing relation must authenticate the three byte arrays.
use ark_ec::PrimeGroup;
use ark_ff::{BigInteger, Field, PrimeField};
use ark_r1cs_std::prelude::*;
use ark_relations::r1cs::{ConstraintSystemRef, SynthesisError};
use ark_secp256k1::{Affine, Fq, Fr, Projective, constraints::GVar};

type Bit = Boolean<Fq>;
type Byte = UInt8<Fq>;
type Res<T> = Result<T, SynthesisError>;

fn le(bytes: &[Byte]) -> Res<Vec<Bit>> {
    let mut bits = Vec::new();
    for byte in bytes.iter().rev() {
        bits.extend(byte.to_bits_le()?);
    }
    Ok(bits)
}

// Both DER INTEGERs have exactly 32 bytes in this profile. A positive
// nonzero first byte below 128 implies 0 < scalar < 2^255 < n.
fn integer(bytes: &[Byte]) -> Res<Vec<Bit>> {
    let bits = le(bytes)?;
    bits[255].enforce_equal(&Bit::FALSE)?;
    Bit::kary_or(&bits[248..255])?.enforce_equal(&Bit::TRUE)?;
    Ok(bits)
}

// Enforce the integer equality x = r + lift*n, never merely equality mod p.
// Two 128-bit equations have sides < 2^129. No carry out of the high limb.
fn x_coordinate(cs: ConstraintSystemRef<Fq>, x: &[Bit], r: &[Bit]) -> Res<()> {
    let n = Fr::MODULUS;
    let lift = Bit::new_witness(cs.clone(), || {
        let bits = x.iter().map(|v| v.value()).collect::<Res<Vec<_>>>()?;
        Ok(ark_ff::BigInt::<4>::from_bits_le(&bits) >= n)
    })?;
    let limbs = n.to_bytes_le();
    let low = u128::from_le_bytes(limbs[..16].try_into().unwrap());
    let high = u128::from_le_bytes(limbs[16..].try_into().unwrap());
    let carry = Bit::new_witness(cs, || {
        let mut a = 0u128;
        for (i, bit) in r[..128].iter().enumerate() {
            a |= (bit.value()? as u128) << i;
        }
        Ok(lift.value()? && a.overflowing_add(low).1)
    })?;
    let q = Bit::le_bits_to_fp(&[lift])?;
    let c = Bit::le_bits_to_fp(&[carry])?;
    let radix = Fq::from(2u64).pow([128u64]);
    (Bit::le_bits_to_fp(&r[..128])? + &q * Fq::from(low))
        .enforce_equal(&(Bit::le_bits_to_fp(&x[..128])? + &c * radix))?;
    (Bit::le_bits_to_fp(&r[128..])? + q * Fq::from(high) + c)
        .enforce_equal(&Bit::le_bits_to_fp(&x[128..])?)
}

/// Fixed v11 signature shape (70 DER bytes + ForkID ALL). Advice consists
/// of Q and R. Neither point is trusted. Use the caller's byte variables.
pub fn enforce(
    cs: ConstraintSystemRef<Fq>,
    key: &[Byte; 33],
    sig: &[Byte; 71],
    digest: &[Byte; 32],
    advice: (Affine, Affine),
) -> Res<()> {
    let z = le(digest)?;
    for (i, value) in [
        (0, 0x30),
        (1, 68),
        (2, 2),
        (3, 32),
        (36, 2),
        (37, 32),
        (70, 0x41),
    ] {
        sig[i].enforce_equal(&Byte::constant(value))?;
    }
    let r = integer(&sig[4..36])?;
    let s = integer(&sig[38..70])?;
    let mut half = Fr::MODULUS;
    half.div2();
    Bit::enforce_smaller_or_equal_than_le(&s, half)?;
    let q = GVar::new_witness(cs.clone(), || Ok(advice.0))?;
    let point = GVar::new_witness(cs.clone(), || Ok(advice.1))?;
    let qa = q.to_affine()?;
    qa.infinity.enforce_equal(&Bit::FALSE)?;
    qa.x.to_bits_le()?.enforce_equal(&le(&key[1..])?)?;
    let prefix = key[0].to_bits_le()?;
    prefix[0].enforce_equal(&qa.y.to_bits_le()?[0])?;
    prefix[1..].enforce_equal(&Byte::constant(2).to_bits_le()?[1..])?;
    let ra = point.to_affine()?;
    ra.infinity.enforce_equal(&Bit::FALSE)?;
    x_coordinate(cs, &ra.x.to_bits_le()?, &r)?;
    // Since n is prime and s != 0, this determines R uniquely. All 256
    // digest bits participate. Reduction is implicit in the order-n group.
    let g = GVar::constant(Projective::generator());
    let rhs = g.scalar_mul_le(z.iter())? + q.scalar_mul_le(r.iter())?;
    point.scalar_mul_le(s.iter())?.enforce_equal(&rhs)
}
