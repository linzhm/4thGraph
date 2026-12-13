use ff::PrimeField;
use halo2_proofs::{
    circuit::{Layouter, SimpleFloorPlanner, Value},
    plonk::{
        create_proof, keygen_pk, keygen_vk, verify_proof, Advice, Circuit, Column,
        ConstraintSystem, Error, Fixed, Instance, SingleVerifier,
    },
    poly::{commitment::Params, Rotation},
    transcript::{Blake2bRead, Blake2bWrite, Challenge255, Transcript},
};
use pasta_curves::{pallas::Affine, Fq};
use rand_chacha::{rand_core::SeedableRng, ChaCha20Rng};
use std::{io, io::Cursor};

const K: u32 = 3;
const PROOF_BYTES: usize = 19 * 32;

#[derive(Clone, Copy)]
struct SquareConfig {
    advice: Column<Advice>,
    instance: Column<Instance>,
    enabled: Column<Fixed>,
}

#[derive(Clone, Default)]
struct Square(Value<Fq>);

impl Circuit<Fq> for Square {
    type Config = SquareConfig;
    type FloorPlanner = SimpleFloorPlanner;

    fn without_witnesses(&self) -> Self {
        Self::default()
    }

    fn configure(meta: &mut ConstraintSystem<Fq>) -> Self::Config {
        let config = SquareConfig {
            advice: meta.advice_column(),
            instance: meta.instance_column(),
            enabled: meta.fixed_column(),
        };
        meta.create_gate("row zero square", |meta| {
            let a = meta.query_advice(config.advice, Rotation::cur());
            let public = meta.query_instance(config.instance, Rotation::cur());
            let enabled = meta.query_fixed(config.enabled);
            vec![enabled * (a.square() - public)]
        });
        config
    }

    fn synthesize(
        &self,
        config: Self::Config,
        mut layouter: impl Layouter<Fq>,
    ) -> Result<(), Error> {
        layouter.assign_region(
            || "square",
            |mut region| {
                region.assign_advice(|| "root", config.advice, 0, || self.0)?;
                region.assign_fixed(|| "enable", config.enabled, 0, || Value::known(Fq::one()))?;
                Ok(())
            },
        )
    }
}

// Export precisely the common scalar supplied by the upstream verification key.
#[derive(Default)]
struct KeyScalar(Option<Fq>);

impl Transcript<Affine, Challenge255<Affine>> for KeyScalar {
    fn squeeze_challenge(&mut self) -> Challenge255<Affine> {
        unreachable!("key initialization only absorbs one scalar")
    }

    fn common_point(&mut self, _: Affine) -> io::Result<()> {
        unreachable!("key initialization only absorbs one scalar")
    }

    fn common_scalar(&mut self, value: Fq) -> io::Result<()> {
        assert!(self.0.replace(value).is_none());
        Ok(())
    }
}

fn hex(data: &[u8]) -> String {
    data.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn main() {
    // The witnesses and deterministic seeds are public and for fixtures only.
    let (public, root, seed) = match std::env::args().skip(1).collect::<Vec<_>>().as_slice() {
        [] => (9, Fq::from(3), 0x48),
        [flag] if flag == "--alternate" => (9, -Fq::from(3), 0x49),
        [flag] if flag == "--distinct" => (16, Fq::from(4), 0x50),
        _ => panic!("usage: halo2-pasta-ipa-fixture [--alternate | --distinct]"),
    };
    let other_public = Fq::from(if public == 9 { 16 } else { 9 });
    let public = Fq::from(public);
    let mut params_bytes = Vec::new();
    Params::<Affine>::new(K).write(&mut params_bytes).unwrap();
    let mut params_reader = Cursor::new(&params_bytes);
    let params = Params::<Affine>::read(&mut params_reader).unwrap();
    assert_eq!(params_reader.position(), params_bytes.len() as u64);
    let mut roundtrip = Vec::new();
    params.write(&mut roundtrip).unwrap();
    assert_eq!(roundtrip, params_bytes);
    let public_encoding = public.to_repr();
    assert_eq!(Fq::from_repr(public_encoding).unwrap(), public);

    let empty = Square::default();
    let vk = keygen_vk(&params, &empty).unwrap();
    let mut vk_scalar = KeyScalar::default();
    vk.hash_into(&mut vk_scalar).unwrap();
    let pk = keygen_pk(&params, vk, &empty).unwrap();

    let mut writer = Blake2bWrite::<_, Affine, Challenge255<_>>::init(Vec::new());
    create_proof(
        &params,
        &pk,
        &[Square(Value::known(root))],
        &[&[&[public]]],
        ChaCha20Rng::from_seed([seed; 32]),
        &mut writer,
    )
    .unwrap();
    let proof = writer.finalize();
    assert_eq!(proof.len(), PROOF_BYTES);

    let accepts = |bytes: &[u8], instances: &[&[Fq]]| {
        let mut reader = Cursor::new(bytes);
        verify_proof(
            &params,
            pk.get_vk(),
            SingleVerifier::new(&params),
            &[instances],
            &mut Blake2bRead::<_, Affine, Challenge255<_>>::init(&mut reader),
        )
        .is_ok()
            && reader.position() == bytes.len() as u64
    };
    assert!(accepts(&proof, &[&[public]]));
    assert!(!accepts(&proof, &[&[other_public]]));
    assert!(!accepts(&proof, &[]));
    assert!(!accepts(&proof, &[&[public], &[other_public]]));
    assert!(!accepts(&proof, &[&[other_public, public]]));
    assert!(!accepts(&proof[..proof.len() - 1], &[&[public]]));
    let mut changed = proof.clone();
    changed[proof.len() - 32] ^= 1;
    assert!(!accepts(&changed, &[&[public]]));
    println!("{{");
    println!("  \"public_le\": \"{}\",", hex(&public_encoding));
    println!(
        "  \"vk_scalar_le\": \"{}\",",
        hex(&vk_scalar.0.unwrap().to_repr())
    );
    println!("  \"parameters\": \"{}\",", hex(&params_bytes));
    println!("  \"proof\": \"{}\"", hex(&proof));
    println!("}}");
}
