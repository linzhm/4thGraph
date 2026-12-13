use std::{error::Error as StdError, fs::File, io::Read, path::Path};

use midnight_curves::{Bls12, Fq};
use midnight_proofs::{
    circuit::{Layouter, SimpleFloorPlanner, Value},
    plonk::{
        Advice, Circuit, Column, ConstraintSystem, Constraints, Error, Instance, Selector,
        VerifyingKey, create_proof, keygen_pk, keygen_vk_with_k, prepare,
    },
    poly::{
        Error as KzgError, Rotation,
        commitment::Guard,
        kzg::{
            KZGCommitmentScheme,
            params::{ParamsKZG, ParamsVerifierKZG},
        },
    },
    transcript::{Blake2b256, CircuitTranscript, Transcript},
    utils::SerdeFormat,
};
use rand_core::OsRng;
use sha2::{Digest, Sha256};

const K: u32 = 4;
const SRS_BYTES: u64 = 3460;
const SRS_SHA256: &str = "232f401fad10c7ddf8828d2aa4c85c6506c5da09795998cecaeb9f75fc8f6ada";
type Pcs = KZGCommitmentScheme<Bls12>;
type PlonkTranscript = CircuitTranscript<Blake2b256>;

#[derive(Clone)]
struct Square(Value<Fq>);

#[derive(Clone)]
struct Columns {
    value: Column<Advice>,
    public: Column<Instance>,
    square: Selector,
}

impl Circuit<Fq> for Square {
    type Config = Columns;
    type FloorPlanner = SimpleFloorPlanner;

    fn without_witnesses(&self) -> Self {
        Square(Value::unknown())
    }

    fn configure(meta: &mut ConstraintSystem<Fq>) -> Columns {
        let cols = Columns {
            value: meta.advice_column(),
            public: meta.instance_column(),
            square: meta.selector(),
        };
        meta.create_gate("square equals public result", |meta| {
            let value = meta.query_advice(cols.value, Rotation::cur());
            let public = meta.query_instance(cols.public, Rotation::cur());
            Constraints::with_selector(cols.square, vec![value.clone() * value - public])
        });
        cols
    }

    fn synthesize(&self, cols: Columns, mut layouter: impl Layouter<Fq>) -> Result<(), Error> {
        layouter.assign_region(
            || "one square",
            |mut region| {
                cols.square.enable(&mut region, 0)?;
                region.assign_advice(|| "private value", cols.value, 0, || self.0)?;
                Ok(())
            },
        )
    }
}

fn load_srs(path: &Path) -> Result<ParamsKZG<Bls12>, Box<dyn StdError>> {
    let mut bytes = Vec::with_capacity(SRS_BYTES as usize);
    File::open(path)?
        .take(SRS_BYTES + 1)
        .read_to_end(&mut bytes)?;
    if bytes.len() as u64 != SRS_BYTES || bytes[..4] != K.to_le_bytes() {
        return Err("expected the exact k=4 extended SRS size and header".into());
    }
    if format!("{:x}", Sha256::digest(&bytes)) != SRS_SHA256 {
        return Err("Midnight catalog SHA-256 mismatch".into());
    }
    let mut reader = bytes.as_slice();
    let params = ParamsKZG::read_with_max_k(&mut reader, SerdeFormat::RawBytes, Some(K))?;
    if !reader.is_empty() {
        return Err("SRS has unconsumed bytes".into());
    }
    Ok(params)
}

fn verify(
    vk: &VerifyingKey<Fq, Pcs>,
    params: &ParamsVerifierKZG<Bls12>,
    proof: &[u8],
    public: u64,
) -> Result<Result<(), KzgError>, Error> {
    let mut transcript = PlonkTranscript::init_from_bytes(proof);
    let value = [Fq::from(public)];
    let guard = prepare::<Fq, Pcs, _>(vk, &[value.as_slice()], &mut transcript)?;
    Ok(guard.verify(params))
}

fn run(params: ParamsKZG<Bls12>) -> Result<(), Box<dyn StdError>> {
    let circuit = Square(Value::known(Fq::from(7)));
    let vk = keygen_vk_with_k::<Fq, Pcs, _>(&params, &circuit.without_witnesses(), K)?;
    let pk = keygen_pk(vk, &circuit.without_witnesses())?;
    let mut transcript = PlonkTranscript::init();
    create_proof::<Fq, Pcs, _, _>(
        &params,
        &pk,
        &circuit,
        &[&[Fq::from(49)]],
        &mut transcript,
        OsRng,
    )?;

    let mut vk_bytes = Vec::new();
    pk.get_vk().write(&mut vk_bytes, SerdeFormat::Processed)?;
    let mut verifier_bytes = Vec::new();
    params
        .verifier_params()
        .write(&mut verifier_bytes, SerdeFormat::Processed)?;
    drop(pk);
    drop(params);

    let mut vk_reader = &vk_bytes[..];
    let vk = VerifyingKey::read::<_, Square>(&mut vk_reader, SerdeFormat::Processed)?;
    let mut param_reader = &verifier_bytes[..];
    let verifier = ParamsVerifierKZG::read(&mut param_reader, SerdeFormat::Processed)?;
    if !vk_reader.is_empty() || !param_reader.is_empty() {
        return Err("verifier material has unconsumed bytes".into());
    }
    let proof = transcript.finalize();
    verify(&vk, &verifier, &proof, 49)?
        .map_err(|err| format!("expected public 49 to verify: {err:?}"))?;
    if !matches!(
        verify(&vk, &verifier, &proof, 50)?,
        Err(KzgError::OpeningError)
    ) {
        return Err("expected an opening rejection for the ordinary wrong public value 50".into());
    }

    println!(
        "srs_bytes={SRS_BYTES} domain=2^{K} proof_bytes={} vk_processed_bytes={} kzg_verifier_processed_bytes={}",
        proof.len(),
        vk_bytes.len(),
        verifier_bytes.len()
    );
    println!("public_49=accepted public_50=rejected reason=OpeningError");
    Ok(())
}

fn main() -> Result<(), Box<dyn StdError>> {
    let mut args = std::env::args_os().skip(1);
    let path = args
        .next()
        .ok_or("usage: fourthgraph-midnight-interop <midnight-srs-2p4>")?;
    if args.next().is_some() {
        return Err("expected a single local Midnight SRS path".into());
    }
    run(load_srs(Path::new(&path))?)
}
