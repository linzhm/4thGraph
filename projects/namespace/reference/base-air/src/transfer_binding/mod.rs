//! Two independent constraint systems over the same canonical component bytes.
//! A recursive verifier must bind them before this can become a STEP.
mod gold;
mod hash160;
#[path = "../owner_curve.rs"]
mod owner_curve;
use ark_crypto_primitives::crh::sha256::constraints::Sha256Gadget;
use ark_ec::{AffineRepr, CurveGroup, PrimeGroup};
use ark_ff::{BigInteger, Field, PrimeField};
use ark_r1cs_std::prelude::*;
use ark_relations::r1cs::{ConstraintSystem, SynthesisError};
use ark_secp256k1::{Affine, Fq, Fr, Projective};
use p3_sha256::Sha256;
use p3_symmetric::CryptographicHasher;
use std::io::Read;
type Byte = UInt8<Fq>;
type Res<T> = Result<T, SynthesisError>;
const OUT: usize = 30947 - 4 - 15232 - 5 * 34;
const KEY: usize = 44 + 39 + 57;
const IMAGE: usize = 44 + 203;
const HASH: usize = IMAGE + 15248 - 40;
const WIDTH: usize = 20 + 32 + 33 + 32 + 71 + 32 + 32;
#[derive(Clone)]
struct Bridge([u8; WIDTH]);
fn archive(group: &str) -> Vec<u8> {
    let data: &[u8] = match group {
        "base" => include_bytes!("../../../fixtures/claim-v11/base.hex.gz"),
        "transfer" => include_bytes!("../../../fixtures/claim-v11/transfer.hex.gz"),
        _ => unreachable!(),
    };
    let mut hex = String::new();
    flate2::read::GzDecoder::new(data)
        .read_to_string(&mut hex)
        .unwrap();
    hex.lines()
        .last()
        .unwrap()
        .as_bytes()
        .chunks_exact(2)
        .map(|v| u8::from_str_radix(std::str::from_utf8(v).unwrap(), 16).unwrap())
        .collect()
}
fn hash256(bytes: &[u8]) -> [u8; 32] {
    Sha256.hash_iter(Sha256.hash_iter(bytes.iter().copied()))
}
fn bridge(raw: &[u8]) -> Bridge {
    let mut v = [0; WIDTH];
    v[..20].copy_from_slice(&raw[OUT + 46..OUT + 66]);
    v[20..52].copy_from_slice(&hash256(&raw[OUT..raw.len() - 4]));
    v[52..85].copy_from_slice(&raw[KEY..KEY + 33]);
    let x = Fq::from_be_bytes_mod_order(&v[53..85]);
    v[85..117].copy_from_slice(&x.square().into_bigint().to_bytes_be());
    v[117..188].copy_from_slice(&raw[KEY + 33..KEY + 104]);
    v[188..220].copy_from_slice(&hash256(raw));
    v[220..].copy_from_slice(&hash256(&raw[IMAGE..IMAGE + 15248]));
    Bridge(v)
}
// The only variable portions of the pinned spend are buyer, key, DER
// and hashOutputs. All other bytes are fixed, including the sponsor.
fn relation(raw: &[u8], values: &Bridge) -> Res<(bool, bool, usize)> {
    let cs = ConstraintSystem::<Fq>::new_ref();
    let pi = values
        .0
        .iter()
        .map(|&v| Byte::new_input(cs.clone(), || Ok(v)))
        .collect::<Res<Vec<_>>>()?;
    let parent = archive("base");
    let old = &parent[131381..parent.len() - 4];
    let prior = include_bytes!("../../../fixtures/claim-v11/settle.bin");
    assert_eq!(hash256(&parent), prior[115..147]);
    assert_eq!(Sha256.hash_iter(old.iter().copied()), prior[151..183]);
    let template = archive("transfer");
    assert_eq!(&template[5..41], &prior[115..151]);
    let mut tx = Byte::constant_vec(&template);
    for range in [
        44 + 40..44 + 60,
        KEY..KEY + 104,
        HASH..HASH + 32,
        OUT + 46..OUT + 66,
    ] {
        for i in range {
            tx[i] = Byte::new_witness(cs.clone(), || Ok(raw[i]))?;
        }
    }
    tx[44 + 40..44 + 60].enforce_equal(&pi[..20])?;
    tx[OUT + 46..OUT + 66].enforce_equal(&pi[..20])?;
    tx[HASH..HASH + 32].enforce_equal(&pi[20..52])?;
    let key: &[Byte; 33] = (&tx[KEY..KEY + 33]).try_into().unwrap();
    key[..].enforce_equal(&pi[52..85])?;
    let x = Boolean::le_bits_to_fp(
        &key[1..]
            .iter()
            .rev()
            .flat_map(|x| x.to_bits_le().unwrap())
            .collect::<Vec<_>>(),
    )?;
    x.square()?.to_bits_le()?.enforce_equal(
        &pi[85..117]
            .iter()
            .rev()
            .flat_map(|v| v.to_bits_le().unwrap())
            .collect::<Vec<_>>(),
    )?;
    hash160::owner(key)?.enforce_equal(&Byte::constant_vec(&old[46..66]))?;
    let owner_bound = cs.is_satisfied()?;
    let image = &tx[IMAGE..IMAGE + 15248];
    let digest = Sha256Gadget::digest(&Sha256Gadget::digest(image)?.0)?.0;
    let sig: &[Byte; 71] = (&tx[KEY + 33..KEY + 104]).try_into().unwrap();
    sig[..].enforce_equal(&pi[117..188])?;
    digest[..].enforce_equal(&pi[220..])?;
    let qx = Fq::from_be_bytes_mod_order(&raw[KEY + 1..KEY + 33]);
    let mut q = Affine::get_point_from_x_unchecked(qx, false).unwrap_or(Affine::generator());
    if q.y.into_bigint().is_odd() != (raw[KEY] & 1 == 1) {
        q = -q;
    }
    let der = &raw[KEY + 33..KEY + 104];
    let r = Fr::from_be_bytes_mod_order(&der[4..36]);
    let s = Fr::from_be_bytes_mod_order(&der[38..70]);
    let z = Fr::from_be_bytes_mod_order(&hash256(&raw[IMAGE..IMAGE + 15248]));
    let point =
        ((Projective::generator() * z + q * r) * s.inverse().unwrap_or_default()).into_affine();
    owner_curve::enforce(
        cs.clone(),
        key,
        sig,
        digest.as_slice().try_into().unwrap(),
        (q, point),
    )?;
    Ok((owner_bound, cs.is_satisfied()?, cs.num_constraints()))
}

#[test]
fn archived_spend() {
    let raw = archive("transfer");
    let original = bridge(&raw);
    let check = |name: &str, raw: &[u8], v: &Bridge, g: bool, r: bool| {
        let failures = gold::verify(raw, v, None);
        let (owner, sat, n) = relation(raw, v).unwrap();
        println!(
            "{name}: Goldilocks failures={failures} owner={owner} R1CS satisfied={sat} constraints={n}"
        );
        assert_eq!((failures == 0, sat), (g, r));
        owner
    };
    check("archived", &raw, &original, true, true);
    let mut buyer = raw.clone();
    buyer[OUT + 46] ^= 1;
    buyer[44 + 40] ^= 1;
    let changed = bridge(&buyer);
    buyer[HASH..HASH + 32].copy_from_slice(&changed.0[20..52]);
    assert_ne!(hash256(&buyer), hash256(&raw));
    check("stale digest and txid", &buyer, &changed, false, false);
    assert!(check("rebound buyer", &buyer, &bridge(&buyer), true, false));
    let mut other = raw.clone();
    other[KEY] ^= 1;
    assert!(!check(
        "opposite SEC1 point",
        &other,
        &bridge(&other),
        true,
        false
    ));
    let mut truncated = original.clone();
    truncated.0[85] ^= 128;
    check("changed high square byte", &raw, &truncated, false, false);
    assert!(gold::verify(&raw, &original, Some(1584)) > 0);
    // x=p+1 and x=1 have the same residue. Rebuild every commitment.
    // The byte and square links are consistent, only the bounds reject it.
    let mut invalid = raw.clone();
    let mut p = Fq::MODULUS;
    p.add_with_carry(&ark_ff::BigInt::<4>::from(1u64));
    invalid[KEY + 1..KEY + 33].copy_from_slice(&p.to_bytes_be());
    check(
        "noncanonical x=p+1",
        &invalid,
        &bridge(&invalid),
        false,
        false,
    );
    let mut bad_image = raw.clone();
    bad_image[IMAGE + 68] ^= 1;
    check(
        "substituted preimage outpoint",
        &bad_image,
        &bridge(&bad_image),
        false,
        false,
    );
    println!("carry and out-of-range x rejected");
}
