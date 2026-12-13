// Local oracle for the globals commitment and the first receipt-specific challenge.
use std::{env, path::Path};

use anyhow::{bail, ensure, Context, Result};
use fourthgraph_risc0_receipt::{read_receipt, PARAMETERS, SEAL_OUTPUT_WORDS, SUITE};
use hex::FromHex;
use risc0_circuit_recursion::{CircuitImpl, CIRCUIT};
use risc0_zkp::{
    adapter::{CircuitInfo, TapsProvider, REGISTER_GROUP_CODE, REGISTER_GROUP_DATA},
    core::{
        digest::{Digest, DIGEST_WORDS},
        hash::{poseidon2::Poseidon2HashSuite, HashSuite},
    },
    field::baby_bear::{BabyBear, BabyBearElem},
    verify::{ReadIOP, Verifier},
    INV_RATE, MAX_CYCLES_PO2, QUERIES,
};

fn words_hex(words: impl IntoIterator<Item = u32>) -> String {
    hex::encode(
        words
            .into_iter()
            .flat_map(u32::to_le_bytes)
            .collect::<Vec<_>>(),
    )
}

fn print_commitment(suite: &HashSuite<BabyBear>, seal: &[u32]) -> Result<()> {
    let mut iop = ReadIOP::new(seal, suite.rng.as_ref());
    let elements = iop.read_field_elem_slice::<BabyBearElem>(SEAL_OUTPUT_WORDS + 1)?;
    let trace_po2 = elements[SEAL_OUTPUT_WORDS].as_u32_montgomery();
    ensure!(
        trace_po2 as usize <= MAX_CYCLES_PO2,
        "trace po2 exceeds verifier maximum"
    );

    println!(
        "seal_prefix_hex={}",
        words_hex(elements.iter().map(BabyBearElem::as_u32_montgomery))
    );
    println!("trace_po2={trace_po2}");
    let commitment = suite.hashfn.hash_elem_slice(elements);
    println!(
        "commitment_hex={}",
        words_hex(commitment.as_words().iter().copied())
    );
    Ok(())
}

fn seeded_verifier<'a>(
    suite: &'a HashSuite<BabyBear>,
    seal: &'a [u32],
) -> Result<(Verifier<'a, BabyBear>, usize)> {
    let mut verifier = Verifier::new(CIRCUIT.get_taps(), suite, seal);
    verifier.commit_circuit_info(&CircuitImpl::CIRCUIT_INFO);
    let (_, trace_po2) = verifier.read_slice_with_po2(CircuitImpl::OUTPUT_SIZE)?;
    Ok((verifier, trace_po2))
}

fn print_first_challenge(suite: &HashSuite<BabyBear>, seal: &[u32]) -> Result<()> {
    // Sample a separate verifier at the checkpoint so this does not advance the real transcript.
    let (mut checkpoint, _) = seeded_verifier(suite, seal)?;
    let globals_lane = checkpoint.read_rng(1)[0].as_u32();

    let (mut verifier, trace_po2) = seeded_verifier(suite, seal)?;
    let domain = INV_RATE * (1 << trace_po2);
    // The pinned verifier reads the largest power-of-two row at most QUERIES,
    // below the leaf layer. Both register groups have the same domain.
    let top_size = 1 << (domain / 2).min(QUERIES).ilog2();
    ensure!(top_size == 32, "expected two 32-digest top rows");
    // Matches verify(): commit the code root, then the data root, then sample the mix.
    let code_root = *verifier.verify_group(REGISTER_GROUP_CODE)?;
    let data_root = *verifier.verify_group(REGISTER_GROUP_DATA)?;
    let first_challenge = verifier.read_rng(CircuitImpl::MIX_SIZE)[0].as_u32();

    let end = CircuitImpl::OUTPUT_SIZE + 1 + 2 * DIGEST_WORDS * top_size;
    let raw_prefix = seal.get(..end).context("missing transcript prefix")?;
    println!(
        "transcript_prefix_hex={}",
        words_hex(raw_prefix.iter().copied())
    );
    println!("trace_po2={trace_po2}");
    println!(
        "code_root_hex={}",
        words_hex(code_root.as_words().iter().copied())
    );
    println!(
        "data_root_hex={}",
        words_hex(data_root.as_words().iter().copied())
    );
    println!("globals_lane_u32={globals_lane}");
    println!("first_challenge_u32={first_challenge}");
    Ok(())
}

fn main() -> Result<()> {
    let args: Vec<_> = env::args_os().skip(1).collect();
    let (path, first_challenge) = match args.as_slice() {
        [path] => (path, false),
        [command, path] if command == "first-challenge" => (path, true),
        _ => bail!("usage: risc0-transcript-reference [first-challenge] RECEIPT"),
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
    if first_challenge {
        print_first_challenge(&suite, &succinct.seal)
    } else {
        print_commitment(&suite, &succinct.seal)
    }
}
