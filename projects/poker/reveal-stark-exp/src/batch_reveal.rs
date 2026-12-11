//! Batched verifier of the six archived Ziffle Chaum–Pedersen proofs.

use k256::elliptic_curve::{
    PrimeField, bigint::U256, group::prime::PrimeCurveAffine, sec1::FromEncodedPoint,
};
use k256::{AffinePoint, EncodedPoint, FieldBytes, Scalar};

#[cfg(not(target_os = "zkvm"))]
use k256::ProjectivePoint;

use crate::original::{
    BUNDLE, CARD_TABLE, HALF_P, HEADER, SEATS, SHARE, challenge, context, field_bytes_le, hash,
};

pub use crate::original::STATEMENT;
pub const REQUEST: usize = HEADER + BUNDLE + (3 + SEATS) * 32;

const BATCH_DOMAIN: &[u8] = b"4thgraph/poker/ziffle-dleq-batch/v1";
const TERM_COUNT: usize = 2 + 4 * SEATS;
type Term = (AffinePoint, Scalar);

#[cfg(target_os = "zkvm")]
#[path = "batch_msm.rs"]
mod msm;

fn point(wire: &[u8], y_le: &[u8]) -> Option<AffinePoint> {
    let negative = match wire[32] {
        0 => false,
        128 => true,
        _ => return None,
    };
    let x = field_bytes_le(&wire[..32]);
    let y = field_bytes_le(y_le);
    if (U256::from_be_slice(&y) > HALF_P) != negative {
        return None;
    }
    let affine = Option::<AffinePoint>::from(AffinePoint::from_encoded_point(
        &EncodedPoint::from_affine_coordinates(&x, &y, false),
    ))?;
    (!bool::from(affine.is_identity())).then_some(affine)
}

fn weight(seed: &[u8; 32], seat: usize, equation: u8) -> Scalar {
    let digest = hash(&[BATCH_DOMAIN, seed, &[seat as u8, equation]]);
    let mut bytes = FieldBytes::default();
    bytes[16..].copy_from_slice(&digest[..16]);
    // Uniform on [1, 2^128] in the random oracle model. No coefficient is zero.
    Option::<Scalar>::from(Scalar::from_repr(bytes)).unwrap() + Scalar::ONE
}

#[cfg(not(target_os = "zkvm"))]
fn batch_is_identity(terms: &[Term; TERM_COUNT]) -> bool {
    let residue = terms
        .iter()
        .fold(ProjectivePoint::IDENTITY, |sum, (point, scalar)| {
            sum + ProjectivePoint::from(*point) * scalar
        });
    residue == ProjectivePoint::IDENTITY
}

#[cfg(target_os = "zkvm")]
use msm::{batch_is_identity, ciphertext_matches};

#[cfg(not(target_os = "zkvm"))]
fn ciphertext_matches(card: AffinePoint, tokens: &[AffinePoint; SEATS], c2: AffinePoint) -> bool {
    let total = tokens
        .iter()
        .fold(ProjectivePoint::from(card), |total, token| total + token);
    total == ProjectivePoint::from(c2)
}

pub fn check(request: &[u8; REQUEST]) -> Result<[u8; STATEMENT], &'static str> {
    let (header, rest) = request.split_at(HEADER);
    let (bundle, y_hints) = rest.split_at(BUNDLE);
    let y_hint = |i: usize| &y_hints[i * 32..(i + 1) * 32];
    if !(13..=15).contains(&header[100]) {
        return Err("not a Flop slot");
    }
    let c1_wire = &header[101..134];
    let c1 = point(c1_wire, y_hint(0)).ok_or("invalid c1")?;
    let c2 = point(&header[134..167], y_hint(1)).ok_or("invalid c2")?;
    let card = usize::from(bundle[BUNDLE - 1]);
    if card >= 52 {
        return Err("invalid card index");
    }
    let card_point = point(&CARD_TABLE[33 * card..33 * (card + 1)], y_hint(2))
        .ok_or("invalid canonical card")?;

    // Fix the exact old public statement, including every response in the
    // ordered raw bundle, before deriving independent weights for each equation.
    let mut journal = [0; STATEMENT];
    journal[..HEADER].copy_from_slice(header);
    journal[HEADER] = card as u8;
    journal[HEADER + 1..].copy_from_slice(&hash(&[bundle]));
    let seed = hash(&[BATCH_DOMAIN, &journal]);

    let mut terms = [(AffinePoint::IDENTITY, Scalar::ZERO); TERM_COUNT];
    let mut g_factor = Scalar::ZERO;
    let mut c1_factor = Scalar::ZERO;
    let mut tokens = [AffinePoint::IDENTITY; SEATS];
    for (seat, share) in bundle[..BUNDLE - 1].chunks_exact(SHARE).enumerate() {
        let key_wire = &header[167 + 33 * seat..167 + 33 * (seat + 1)];
        let key = point(key_wire, y_hint(3 + seat)).ok_or("invalid roster key")?;
        let token = point(&share[..33], &share[131..163]).ok_or("invalid token point")?;
        let t_g = point(&share[33..66], &share[163..195]).ok_or("invalid t_g point")?;
        let t_c1 = point(&share[66..99], &share[195..227]).ok_or("invalid t_c1 point")?;
        let scalar = field_bytes_le(&share[99..131]);
        let z = Option::<Scalar>::from(Scalar::from_repr(scalar)).ok_or("noncanonical response")?;
        let e = challenge(&context(header, seat as u8), key_wire, c1_wire, share);

        // The two weighted residuals are a(zG + ePK - t_g) and b(zC1 + eU - t_c1).
        let a = weight(&seed, seat, 0);
        let b = weight(&seed, seat, 1);
        g_factor += a * z;
        c1_factor += b * z;
        terms[2 + 4 * seat..6 + 4 * seat].copy_from_slice(&[
            (key, a * e),
            (token, b * e),
            (-t_g, a),
            (-t_c1, b),
        ]);
        tokens[seat] = token;
    }
    if !ciphertext_matches(card_point, &tokens, c2) {
        return Err("claimed card does not open ciphertext");
    }
    terms[0] = (AffinePoint::GENERATOR, g_factor);
    terms[1] = (c1, c1_factor);
    if !batch_is_identity(&terms) {
        return Err("invalid batched DLEQ equations");
    }
    Ok(journal)
}
