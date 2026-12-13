//! Local cost probe for one positive distribution, not a chain verifier.
#[cfg(feature = "bls381")]
use ark_bls12_381::{Bls12_381 as Curve, Fr};
#[cfg(not(feature = "bls381"))]
use ark_bn254::{Bn254 as Curve, Fr};
use ark_crypto_primitives::crh::sha256::constraints::Sha256Gadget;
use ark_groth16::{prepare_verifying_key, Groth16, Proof};
use ark_r1cs_std::{fields::fp::FpVar, prelude::*};
use ark_relations::r1cs::{ConstraintSynthesizer, ConstraintSystemRef, SynthesisError};
use ark_serialize::{CanonicalDeserialize, CanonicalSerialize};
use rand::rngs::OsRng;
use sha2::{Digest, Sha256};
use std::time::Instant;

type G = Groth16<Curve>;
type Var = FpVar<Fr>;
type Byte = UInt8<Fr>;
const MAX: u64 = 2_100_000_000_000_000 - 22_000;

#[derive(Clone)]
struct Distribution {
    total: u64,
    pot: u64,
    table: Vec<u8>,
    payments: Vec<u8>,
}

impl Distribution {
    // Full-data reference. Check payouts using integer division, independently of R1CS.
    fn check_opening(&self) {
        assert!(self.total > 0 && self.pot <= MAX);
        let mut prefix = 0u128;
        let mut paid = 0u128;
        for (row, out) in self
            .table
            .chunks_exact(28)
            .zip(self.payments.chunks_exact(34))
        {
            let weight = u64::from_le_bytes(row[20..].try_into().unwrap());
            assert!((1..=MAX).contains(&weight));
            prefix += weight as u128;
            let upper = self.pot as u128 * prefix / self.total as u128;
            let amount = u64::from_le_bytes(out[..8].try_into().unwrap());
            assert!(amount > 0 && amount as u128 == upper - paid);
            assert_eq!(&out[8..12], &[0x19, 0x76, 0xa9, 0x14]);
            assert_eq!(&out[12..32], &row[..20]);
            assert_eq!(&out[32..], &[0x88, 0xac]);
            paid = upper;
        }
        assert_eq!(prefix, self.total as u128);
        assert_eq!(paid, self.pot as u128);
    }

    fn inputs(&self) -> Vec<Fr> {
        let mut inputs = vec![Fr::from(self.total), Fr::from(self.pot)];
        for raw in [&self.table, &self.payments] {
            for part in Sha256::digest(raw).chunks_exact(16) {
                inputs.push(Fr::from(u128::from_le_bytes(part.try_into().unwrap())));
            }
        }
        inputs
    }
}

fn little(bytes: &[Byte]) -> Result<Var, SynthesisError> {
    Boolean::le_bits_to_fp(&bytes.to_bits_le()?)
}

// Require a field expression to have an unsigned 64-bit representative.
fn bounded(v: Var) -> Result<(), SynthesisError> {
    let bits = v.to_bits_le()?;
    Boolean::le_bits_to_fp(&bits[..64])?.enforce_equal(&v)
}

impl ConstraintSynthesizer<Fr> for Distribution {
    fn generate_constraints(self, cs: ConstraintSystemRef<Fr>) -> Result<(), SynthesisError> {
        let input = self
            .inputs()
            .into_iter()
            .map(|x| Var::new_input(cs.clone(), || Ok(x)))
            .collect::<Result<Vec<_>, _>>()?;
        let (total, pot) = (&input[0], &input[1]);
        bounded(total.clone())?;
        bounded(pot.clone())?;
        bounded(Var::constant(Fr::from(MAX)) - pot)?;
        let table = Byte::new_witness_vec(cs.clone(), &self.table)?;
        let payments = Byte::new_witness_vec(cs, &self.payments)?;
        for (data, expected) in [(&table, &input[2..4]), (&payments, &input[4..6])] {
            for (part, limb) in Sha256Gadget::digest(data)?.0.chunks_exact(16).zip(expected) {
                little(part)?.enforce_equal(limb)?;
            }
        }
        let mut prefix = Var::zero();
        let mut paid = Var::zero();
        for i in 0..self.table.len() / 28 {
            let row = &table[28 * i..28 * (i + 1)];
            let out = &payments[34 * i..34 * (i + 1)];
            out[8..12].enforce_equal(&Byte::constant_vec(&[0x19, 0x76, 0xa9, 0x14]))?;
            out[12..32].enforce_equal(&row[..20])?;
            out[32..].enforce_equal(&Byte::constant_vec(&[0x88, 0xac]))?;
            let weight = little(&row[20..])?;
            weight.enforce_not_equal(&Var::zero())?;
            bounded(Var::constant(Fr::from(MAX)) - &weight)?;
            let amount = little(&out[..8])?;
            amount.enforce_not_equal(&Var::zero())?;
            prefix += weight;
            paid += amount;
            // All integer products fit below 2^132. Floor iff 0 <= r < total.
            let r = pot * &prefix - total * &paid;
            bounded(r.clone())?;
            bounded(total - r - Var::one())?;
        }
        prefix.enforce_equal(total)?;
        paid.enforce_equal(pot)
    }
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    println!("curve={}", std::any::type_name::<Curve>());
    let raw = std::fs::read(std::env::args().nth(1).expect("expected reward sample"))?;
    // Each fixed row count has a distinct circuit and a fresh local setup.
    let rows = match raw.len() {
        450 => 7,
        1938 => 31,
        _ => return Err("expected seven or 31 fixed rows".into()),
    };
    let sample = Distribution {
        total: u64::from_le_bytes(raw[..8].try_into()?),
        pot: u64::from_le_bytes(raw[8..16].try_into()?),
        table: raw[16..16 + 28 * rows].to_vec(),
        payments: raw[16 + 28 * rows..].to_vec(),
    };
    println!(
        "rows={rows} total={} pot={} sample_sha256={:x}",
        sample.total,
        sample.pot,
        Sha256::digest(&raw)
    );
    let public = sample.inputs();
    let start = Instant::now();
    for _ in 0..10000 {
        let opened = std::hint::black_box(&sample);
        assert_eq!(opened.inputs(), public);
        opened.check_opening();
    }
    println!(
        "full_data_runs=10000 mean_ns={}",
        start.elapsed().as_nanos() / 10000
    );
    let mut rng = OsRng;
    let start = Instant::now();
    let pk = G::generate_random_parameters_with_reduction(sample.clone(), &mut rng)?;
    let vk = prepare_verifying_key(&pk.vk);
    println!(
        "setup_ms={} vk_bytes={}",
        start.elapsed().as_millis(),
        pk.vk.compressed_size()
    );
    let start = Instant::now();
    let proof = G::create_random_proof_with_reduction(sample.clone(), &pk, &mut rng)?;
    let mut bytes = vec![];
    proof.serialize_compressed(&mut bytes)?;
    println!(
        "prove_ms={} proof_bytes={}",
        start.elapsed().as_millis(),
        bytes.len()
    );
    let mut times = Vec::new();
    for i in 0..105 {
        let start = Instant::now();
        let inputs = std::hint::black_box(public.as_slice());
        let parsed = Proof::<Curve>::deserialize_compressed(&bytes[..])?;
        assert!(G::verify_proof(&vk, &parsed, inputs)?);
        if i >= 5 {
            times.push(start.elapsed().as_micros());
        }
    }
    times.sort_unstable();
    println!(
        "verify_runs=100 median_us={} p95_us={}",
        (times[49] + times[50]) / 2,
        times[94]
    );
    let mut other = sample.clone();
    other.pot += 1;
    assert!(!G::verify_proof(&vk, &proof, &other.inputs())?);
    other = sample;
    other.payments[0] ^= 1;
    assert!(!G::verify_proof(&vk, &proof, &other.inputs())?);
    println!("changed_pot_and_payment_rejected=true");
    Ok(())
}
