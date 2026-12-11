//! Experimental RV32IM checker for the Forth slot-13 relation.

use k256::elliptic_curve::{
    PrimeField,
    bigint::{U256, U512},
    group::Group,
    ops::Reduce,
    sec1::{FromEncodedPoint, ToEncodedPoint},
};
use k256::{AffinePoint, EncodedPoint, FieldBytes, ProjectivePoint, Scalar, WideBytes};
use risc0_zkvm::sha::rust_crypto::{Digest, Sha256};

pub(super) const SEATS: usize = 6;
pub(super) const SHARE: usize = 227;
pub(super) const HEADER: usize = 397;
pub(super) const BUNDLE: usize = SEATS * SHARE + 1;
const PROFILE: &[u8] = b"poker-ziffle-secp256k1-six-v1";
const DLEQ_DST: &[u8] = b"ziffle/DLEQ/v1";
pub(super) const HALF_P: U256 =
    U256::from_be_hex("7fffffffffffffffffffffffffffffffffffffffffffffffffffffff7ffffe17");
pub(super) const CARD_TABLE: &[u8; 52 * 33] = include_bytes!("canonical-cards.bin");
pub const REQUEST: usize = HEADER + BUNDLE;
pub const STATEMENT: usize = HEADER + 1 + 32;

pub(super) fn hash(parts: &[&[u8]]) -> [u8; 32] {
    let mut h = Sha256::new();
    for part in parts {
        h.update(part);
    }
    h.finalize().into()
}

fn field(hash: &mut Sha256, data: &[u8]) {
    // This is the eight-byte framing committed by #404/#405 vectors. In
    // particular it must not change to RV32's four-byte usize encoding.
    hash.update((data.len() as u64).to_be_bytes());
    hash.update(data);
}

pub(super) fn context(header: &[u8], seat: u8) -> [u8; 32] {
    let mut h = Sha256::new();
    for part in [
        PROFILE,
        b"decryption-share",
        &header[36..68],
        &header[68..100],
        &[seat, header[100]],
        &[1, 1],
        &header[101..167],
    ] {
        field(&mut h, part);
    }
    h.finalize().into()
}

pub(super) fn challenge(context: &[u8], key: &[u8], c1: &[u8], share: &[u8]) -> Scalar {
    let mut transcript = hash(&[context]);
    for (label, part) in [
        (b"pk".as_slice(), key),
        (b"share", &share[..33]),
        (b"c1", c1),
        (b"t_g", &share[33..66]),
        (b"t_c1", &share[66..99]),
    ] {
        let mut h = Sha256::new();
        h.update(transcript);
        field(&mut h, label);
        field(&mut h, part);
        transcript = h.finalize().into();
    }
    // Arkworks DefaultFieldHasher for Fr consumes 48 bytes in big-endian order.
    let length = [DLEQ_DST.len() as u8];
    let b0 = hash(&[&[0; 48], &transcript, &[0, 48, 0], DLEQ_DST, &length]);
    let b1 = hash(&[&b0, &[1], DLEQ_DST, &length]);
    let xor = core::array::from_fn::<_, 32, _>(|i| b0[i] ^ b1[i]);
    let b2 = hash(&[&xor, &[2], DLEQ_DST, &length]);
    let mut wide = WideBytes::default();
    wide[16..48].copy_from_slice(&b1);
    wide[48..].copy_from_slice(&b2[..16]);
    <Scalar as Reduce<U512>>::reduce_bytes(&wide)
}

pub(super) fn field_bytes_le(input: &[u8]) -> FieldBytes {
    let mut value: [u8; 32] = input.try_into().expect("32-byte field encoding");
    value.reverse();
    FieldBytes::from(value)
}

fn point(wire: &[u8], hint: Option<&[u8]>) -> Option<ProjectivePoint> {
    let negative = match wire[32] {
        0 => false,
        128 => true,
        _ => return None,
    };
    let x = field_bytes_le(&wire[..32]);
    let p = if let Some(hint) = hint {
        let y = field_bytes_le(hint);
        if (U256::from_be_slice(&y) > HALF_P) != negative {
            return None;
        }
        Option::<AffinePoint>::from(AffinePoint::from_encoded_point(
            &EncodedPoint::from_affine_coordinates(&x, &y, false),
        ))?
    } else {
        // SEC1 parity is different from Arkworks' upper-half sign. Decode one
        // square root then choose its sign using the original compressed byte.
        let mut sec = [2u8; 33];
        sec[1..].copy_from_slice(&x);
        let affine = Option::<AffinePoint>::from(AffinePoint::from_encoded_point(
            &EncodedPoint::from_bytes(sec).ok()?,
        ))?;
        let xy = affine.to_encoded_point(false);
        if (U256::from_be_slice(xy.y()?) > HALF_P) == negative {
            affine
        } else {
            -affine
        }
    };
    let result = ProjectivePoint::from(p);
    (!bool::from(result.is_identity())).then_some(result)
}

#[cfg(not(target_os = "zkvm"))]
fn equation(
    expected: ProjectivePoint,
    a: ProjectivePoint,
    z: &Scalar,
    b: ProjectivePoint,
    e: &Scalar,
) -> bool {
    use k256::elliptic_curve::ops::LinearCombination;
    expected == ProjectivePoint::lincomb(&a, z, &b, e)
}

#[cfg(target_os = "zkvm")]
fn equation(
    expected: ProjectivePoint,
    a: ProjectivePoint,
    z: &Scalar,
    b: ProjectivePoint,
    e: &Scalar,
) -> bool {
    use risc0_bigint2::ec::{AffinePoint as EcPoint, Secp256k1Curve};
    type Point = EcPoint<8, Secp256k1Curve>;

    fn words(be: &[u8]) -> [u32; 8] {
        core::array::from_fn(|i| {
            u32::from_be_bytes(be[(7 - i) * 4..(8 - i) * 4].try_into().unwrap())
        })
    }

    fn checked_point(point: ProjectivePoint) -> Point {
        // Point validation has already happened in k256. The precompile takes
        // only affine inputs and verifies the group operations in the VM.
        let affine = point.to_affine().to_encoded_point(false);
        Point::new_unchecked(words(affine.x().unwrap()), words(affine.y().unwrap()))
    }

    let mut az = Point::IDENTITY;
    let mut be = Point::IDENTITY;
    let mut result = Point::IDENTITY;
    checked_point(a).mul(&words(&z.to_bytes()), &mut az);
    checked_point(b).mul(&words(&e.to_bytes()), &mut be);
    az.add(&be, &mut result);
    checked_point(expected).as_u32s() == result.as_u32s()
}

pub fn check(request: &[u8; REQUEST]) -> Result<[u8; STATEMENT], &'static str> {
    let (header, bundle) = request.split_at(HEADER);
    if !(13..=15).contains(&header[100]) {
        return Err("not a Flop slot");
    }
    let c1_wire = &header[101..134];
    let c1 = point(c1_wire, None).ok_or("invalid c1")?;
    let c2 = point(&header[134..167], None).ok_or("invalid c2")?;
    let card = usize::from(bundle[BUNDLE - 1]);
    if card >= 52 {
        return Err("invalid card index");
    }
    let card_point =
        point(&CARD_TABLE[33 * card..33 * (card + 1)], None).ok_or("invalid canonical card")?;
    let mut total = card_point;
    for (seat, share) in bundle[..BUNDLE - 1].chunks_exact(SHARE).enumerate() {
        let key_wire = &header[167 + 33 * seat..167 + 33 * (seat + 1)];
        let key = point(key_wire, None).ok_or("invalid roster key")?;
        let token = point(&share[..33], Some(&share[131..163])).ok_or("invalid token point")?;
        let t_g = point(&share[33..66], Some(&share[163..195])).ok_or("invalid t_g point")?;
        let t_c1 = point(&share[66..99], Some(&share[195..227])).ok_or("invalid t_c1 point")?;
        let scalar = field_bytes_le(&share[99..131]);
        let z = Option::<Scalar>::from(Scalar::from_repr(scalar)).ok_or("noncanonical response")?;
        let e = challenge(&context(header, seat as u8), key_wire, c1_wire, share);
        if !equation(t_g, ProjectivePoint::GENERATOR, &z, key, &e) {
            return Err("invalid first DLEQ equation");
        }
        if !equation(t_c1, c1, &z, token, &e) {
            return Err("invalid second DLEQ equation");
        }
        total += token;
    }
    if total != c2 {
        return Err("claimed card does not open ciphertext");
    }
    let mut journal = [0; STATEMENT];
    journal[..HEADER].copy_from_slice(header);
    journal[HEADER] = card as u8;
    journal[HEADER + 1..].copy_from_slice(&hash(&[bundle]));
    Ok(journal)
}
