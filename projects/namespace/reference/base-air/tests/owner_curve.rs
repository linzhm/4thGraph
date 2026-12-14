//! Isolated R1CS relation over secp256k1 Fq for the archived 70-byte DER shape.
//! Digest, SEC1 key and signature are component inputs, not a replacement STEP ABI.
use ark_ec::{AffineRepr, CurveGroup, PrimeGroup};
use ark_ff::{BigInteger, Field, PrimeField};
use ark_r1cs_std::prelude::*;
use ark_relations::r1cs::{ConstraintSystem, ConstraintSystemRef, SynthesisError};
use ark_secp256k1::{Affine, Fq, Fr, Projective};
use p3_sha256::Sha256;
use p3_symmetric::CryptographicHasher;
use std::io::Read;

#[path = "../src/owner_curve.rs"]
mod owner_curve;

type Byte = UInt8<Fq>;
type Res<T> = Result<T, SynthesisError>;

#[derive(Clone)]
struct Inputs {
    key: [u8; 33],
    sig: [u8; 71],
    digest: [u8; 32],
}

impl Inputs {
    // Native arithmetic supplies assignments only. Use an ordinary valid point
    // as fallback so negative tests must fail constraints, not allocation.
    fn advice(&self) -> (Affine, Affine) {
        let x = Fq::from_be_bytes_mod_order(&self.key[1..]);
        let mut q = Affine::get_point_from_x_unchecked(x, false).unwrap_or(Affine::generator());
        if q.y.into_bigint().is_odd() != (self.key[0] & 1 == 1) {
            q = -q;
        }
        let r = Fr::from_be_bytes_mod_order(&self.sig[4..36]);
        let s = Fr::from_be_bytes_mod_order(&self.sig[38..70]);
        let z = Fr::from_be_bytes_mod_order(&self.digest);
        let point =
            ((Projective::generator() * z + q * r) * s.inverse().unwrap_or_default()).into_affine();
        (
            q,
            if point.is_zero() {
                Affine::generator()
            } else {
                point
            },
        )
    }
    fn synthesize(&self, cs: ConstraintSystemRef<Fq>, advice: (Affine, Affine)) -> Res<()> {
        let input = |bytes: &[u8]| {
            bytes
                .iter()
                .map(|&v| Byte::new_input(cs.clone(), || Ok(v)))
                .collect::<Res<Vec<_>>>()
        };
        let key = input(&self.key)?;
        let sig = input(&self.sig)?;
        let digest = input(&self.digest)?;
        owner_curve::enforce(
            cs,
            key.as_slice().try_into().unwrap(),
            sig.as_slice().try_into().unwrap(),
            digest.as_slice().try_into().unwrap(),
            advice,
        )
    }
}

fn hash256(bytes: &[u8]) -> [u8; 32] {
    Sha256.hash_iter(Sha256.hash_iter(bytes.iter().copied()))
}

fn archive() -> (Inputs, Inputs) {
    let mut hex = String::new();
    flate2::read::GzDecoder::new(&include_bytes!("../../fixtures/claim-v11/transfer.hex.gz")[..])
        .read_to_string(&mut hex)
        .unwrap();
    let raw = hex
        .trim()
        .as_bytes()
        .chunks_exact(2)
        .map(|p| u8::from_str_radix(std::str::from_utf8(p).unwrap(), 16).unwrap())
        .collect::<Vec<_>>();
    let prior = include_bytes!("../../fixtures/claim-v11/settle.bin");
    let endpoint = include_bytes!("../../fixtures/claim-v11/endpoint.bin");
    assert_eq!(hash256(&raw), endpoint[115..147]);
    assert_eq!(&raw[5..41], &prior[115..151]);
    let witness = &raw[44..44 + 15451];
    let intent = &witness[39..200];
    let mut image = witness[203..].to_vec();
    assert_eq!(image.len(), 15248);
    let outputs = raw.len() - 4 - 15232 - 5 * 34;
    let at = image.len() - 40;
    assert_eq!(&image[at..at + 32], &hash256(&raw[outputs..raw.len() - 4]));
    let original = Inputs {
        key: intent[57..90].try_into().unwrap(),
        sig: intent[90..].try_into().unwrap(),
        digest: hash256(&image),
    };
    assert_eq!(
        original
            .digest
            .iter()
            .map(|x| format!("{x:02x}"))
            .collect::<String>(),
        "d455647523a9d944705c3b011f3a8a5ec523e5412d2ae9ef2a09ae19a0243f53"
    );
    let mut changed = raw.clone();
    changed[outputs + 11 + 35] ^= 1;
    changed[44 + 40] ^= 1;
    image[at..at + 32].copy_from_slice(&hash256(&changed[outputs..raw.len() - 4]));
    changed[44 + 203..44 + 15451].copy_from_slice(&image);
    assert_ne!(hash256(&changed), hash256(&raw));
    let buyer = Inputs {
        digest: hash256(&image),
        ..original.clone()
    };
    assert_ne!(buyer.digest, original.digest);
    (original, buyer)
}

#[test]
fn archived_owner_relation() {
    let (original, buyer) = archive();
    let check = |label: &str, v: &Inputs, points, ok| {
        let cs = ConstraintSystem::<Fq>::new_ref();
        v.synthesize(cs.clone(), points).unwrap();
        let sat = cs.is_satisfied().unwrap();
        println!(
            "{label}: satisfied={sat}, constraints={}, witnesses={}",
            cs.num_constraints(),
            cs.num_witness_variables()
        );
        assert_eq!(sat, ok);
    };
    check("original", &original, original.advice(), true);
    check("buyer, fresh R", &buyer, buyer.advice(), false);
    check("buyer, stale R", &buyer, original.advice(), false);
    for (label, index) in [("DER", 1), ("r", 35), ("s", 69), ("ForkID", 70)] {
        let mut v = original.clone();
        v.sig[index] ^= 1;
        check(label, &v, v.advice(), false);
    }
    let mut v = original.clone();
    v.key[0] ^= 1;
    check("signer", &v, v.advice(), false);
    let mut v = original.clone();

    v.sig[38] = 0x7f;
    v.sig[39..70].fill(0xff);
    check("high S", &v, v.advice(), false);
    let mut v = original.clone();
    v.sig[4] = 0;
    check("nonminimal DER integer", &v, v.advice(), false);
    let (q, point) = original.advice();
    check("opposite R, same x", &original, (q, -point), false);
    check("wrong Q advice", &original, (-q, point), false);
    let mut v = original.clone();
    v.digest[0] ^= 128;
    check("digest bit 255", &v, v.advice(), false);
}
