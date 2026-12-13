//! Extract raw receipt inputs and read the next samples with the pinned SDK.

use std::{env, path::Path};

use anyhow::{bail, ensure, Context, Result};
use fourthgraph_risc0_receipt::{read_receipt, PARAMETERS, SUITE};
use hex::FromHex;
use risc0_circuit_recursion::{control_id::ALLOWED_CONTROL_IDS, CircuitImpl, CIRCUIT};
use risc0_zkp::{
    adapter::{
        CircuitInfo, TapsProvider, REGISTER_GROUP_ACCUM, REGISTER_GROUP_CODE, REGISTER_GROUP_DATA,
    },
    core::hash::poseidon2::Poseidon2HashSuite,
    field::{baby_bear::BabyBearElem, ExtElem},
    verify::Verifier,
    INV_RATE, QUERIES,
};
use risc0_zkvm::{
    sha::{Digest, Digestible},
    SuccinctReceiptVerifierParameters,
};

fn words_hex(words: impl IntoIterator<Item = u32>) -> String {
    hex::encode(
        words
            .into_iter()
            .flat_map(u32::to_le_bytes)
            .collect::<Vec<_>>(),
    )
}

fn main() -> Result<()> {
    let args: Vec<_> = env::args_os().skip(1).collect();
    let [path] = args.as_slice() else {
        bail!("usage: next_transcript RECEIPT");
    };
    let receipt = read_receipt(Path::new(path))?;
    let succinct = receipt.inner.succinct()?;
    let params = SuccinctReceiptVerifierParameters::default();
    ensure!(succinct.hashfn == SUITE, "expected Poseidon2 suite");
    ensure!(
        params.digest() == Digest::from_hex(PARAMETERS)?
            && params.digest() == succinct.verifier_parameters,
        "verifier parameter pin mismatch"
    );

    let suite = Poseidon2HashSuite::new_suite();
    let mut verifier = Verifier::new(CIRCUIT.get_taps(), &suite, &succinct.seal);
    verifier.commit_circuit_info(&CircuitImpl::CIRCUIT_INFO);
    let (_, po2) = verifier.read_slice_with_po2(CircuitImpl::OUTPUT_SIZE)?;
    let domain = INV_RATE * (1 << po2);
    let top_size = 1 << (domain / 2).min(QUERIES).ilog2();
    ensure!(top_size == 32, "expected 32-digest top rows");
    let code = *verifier.verify_group(REGISTER_GROUP_CODE)?;
    let inclusion = &succinct.control_inclusion_proof;
    ensure!(
        code == succinct.control_id,
        "seal code root differs from receipt control ID"
    );
    ensure!(
        inclusion.digests.len() == 8 && inclusion.index < 256,
        "unexpected control path shape"
    );
    inclusion.verify(&code, &params.control_root, suite.hashfn.as_ref())?;
    let other_control = ALLOWED_CONTROL_IDS
        .iter()
        .find(|id| **id != code)
        .context("need a distinct control ID")?;
    let data = *verifier.verify_group(REGISTER_GROUP_DATA)?;
    let mix = verifier.read_rng(CircuitImpl::MIX_SIZE);
    let accum = *verifier.verify_group(REGISTER_GROUP_ACCUM)?;
    let poly_mix = verifier.iop().random_ext_elem();

    let prefix = succinct
        .seal
        .get(..3204 / 4)
        .context("missing accumulator row")?;
    let metadata = code
        .as_words()
        .iter()
        .copied()
        .chain([inclusion.index])
        .chain(
            inclusion
                .digests
                .iter()
                .flat_map(|digest| digest.as_words().iter().copied()),
        );
    println!("seal_prefix_hex={}", words_hex(prefix.iter().copied()));
    println!("control_metadata_hex={}", words_hex(metadata));
    println!(
        "other_allowed_control_id_hex={}",
        words_hex(other_control.as_words().iter().copied())
    );
    println!(
        "code_root_hex={}",
        words_hex(code.as_words().iter().copied())
    );
    println!(
        "data_root_hex={}",
        words_hex(data.as_words().iter().copied())
    );
    println!(
        "accum_root_hex={}",
        words_hex(accum.as_words().iter().copied())
    );
    println!(
        "mix_hex={}",
        words_hex(mix.iter().map(BabyBearElem::as_u32))
    );
    println!(
        "poly_mix_hex={}",
        words_hex(poly_mix.subelems().iter().map(BabyBearElem::as_u32))
    );
    println!("control_index={}", inclusion.index);
    Ok(())
}
