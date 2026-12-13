// Reference for only the digest passed into ReadIOP::commit by read_slice_with_po2.
use std::{env, path::Path};

use anyhow::{bail, ensure, Context, Result};
use fourthgraph_risc0_receipt::{read_receipt, PARAMETERS, SEAL_OUTPUT_WORDS, SUITE};
use hex::FromHex;
use risc0_zkp::{
    core::{digest::Digest, hash::poseidon2::Poseidon2HashSuite},
    field::baby_bear::BabyBearElem,
    verify::ReadIOP,
    MAX_CYCLES_PO2,
};

fn main() -> Result<()> {
    let args: Vec<_> = env::args_os().skip(1).collect();
    let [path] = args.as_slice() else {
        bail!("usage: risc0-transcript-reference RECEIPT");
    };
    let receipt = read_receipt(Path::new(path))?;
    let succinct = receipt
        .inner
        .succinct()
        .context("expected a succinct STARK receipt")?;
    ensure!(succinct.hashfn == SUITE, "expected Poseidon2 suite");
    ensure!(
        succinct.verifier_parameters == Digest::from_hex(PARAMETERS)?,
        "receipt parameter pin mismatch"
    );

    let suite = Poseidon2HashSuite::new_suite();
    let mut iop = ReadIOP::new(&succinct.seal, suite.rng.as_ref());
    let elements = iop.read_field_elem_slice::<BabyBearElem>(SEAL_OUTPUT_WORDS + 1)?;
    let trace_po2 = elements[SEAL_OUTPUT_WORDS].as_u32_montgomery();
    ensure!(
        trace_po2 as usize <= MAX_CYCLES_PO2,
        "trace po2 exceeds verifier maximum"
    );
    let prefix: Vec<u8> = elements
        .iter()
        .flat_map(|element| element.as_u32_montgomery().to_le_bytes())
        .collect();

    println!("seal_prefix_hex={}", hex::encode(prefix));
    println!("trace_po2={trace_po2}");
    let commitment = suite.hashfn.hash_elem_slice(elements);
    let commitment_bytes: Vec<u8> = commitment
        .as_words()
        .iter()
        .flat_map(|word| word.to_le_bytes())
        .collect();
    println!("commitment_hex={}", hex::encode(commitment_bytes));
    Ok(())
}
