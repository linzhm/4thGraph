// Receipt encoding, statement binding, and synthetic parser and algebra controls.
use std::{env, fs, path::Path};

use anyhow::{bail, ensure, Context, Result};
use fourthgraph_risc0_receipt::read_receipt;
use hex::FromHex;
use risc0_circuit_recursion::{CircuitImpl, CIRCUIT};
use risc0_zkp::{
    adapter::{CircuitInfo, TapsProvider, REGISTER_GROUP_CODE, REGISTER_GROUP_DATA},
    core::hash::poseidon2::Poseidon2HashSuite,
    field::baby_bear::BabyBearElem,
    verify::{ReadIOP, Verifier},
};
use risc0_zkvm::{
    sha::{Digest, Digestible},
    FakeReceipt, InnerReceipt, Receipt, ReceiptClaim, SuccinctReceiptVerifierParameters,
};

fn write_words(path: &Path, words: impl IntoIterator<Item = u32>) -> Result<()> {
    let bytes: Vec<u8> = words.into_iter().flat_map(u32::to_le_bytes).collect();
    fs::write(path, bytes)?;
    Ok(())
}

fn write_receipt(path: &Path, receipt: &Receipt) -> Result<()> {
    fs::write(path, bincode::serialize(receipt)?)?;
    Ok(())
}

fn write_statement_controls(
    directory: &Path,
    sources: [&Path; 2],
    receipts: [&Receipt; 2],
) -> Result<()> {
    let parameters = SuccinctReceiptVerifierParameters::default();
    let encoded = bincode::serialize(&parameters)?;
    let decoded: SuccinctReceiptVerifierParameters = bincode::deserialize(&encoded)?;
    ensure!(
        bincode::serialize(&decoded)? == encoded,
        "verifier parameters changed after decoding"
    );
    let parameters_digest = decoded.digest();
    println!("verifier-parameters-digest={parameters_digest}");
    println!("verifier-control-root={}", decoded.control_root);
    println!("verifier-parameters-bytes={}", encoded.len());

    for (index, (source, receipt)) in sources.into_iter().zip(receipts).enumerate() {
        let encoded = bincode::serialize(receipt)?;
        ensure!(
            encoded == fs::read(source)?,
            "receipt encoding changed after decoding"
        );
        ensure!(
            receipt.inner.succinct()?.verifier_parameters == parameters_digest,
            "receipt references different verifier parameters"
        );
        println!("receipt-{index}-bytes={}", encoded.len());

        let other_journal = &receipts[1 - index].journal.bytes;
        ensure!(
            &receipt.journal.bytes != other_journal,
            "expected two distinct journals"
        );
        write_receipt(
            &directory.join(format!("crossed-journal-{index}.receipt")),
            &Receipt::new(receipt.inner.clone(), other_journal.clone()),
        )?;
    }
    Ok(())
}

fn write_profile_controls(directory: &Path, receipt: &Receipt, image_id: Digest) -> Result<()> {
    let journal = receipt.journal.bytes.clone();
    let mut wrong_suite = receipt.inner.succinct()?.clone();
    wrong_suite.hashfn = "sha-256".into();
    write_receipt(
        &directory.join("unexpected-suite.receipt"),
        &Receipt::new(InnerReceipt::Succinct(wrong_suite), journal.clone()),
    )?;

    let mut wrong_params = receipt.inner.succinct()?.clone();
    wrong_params.verifier_parameters = Digest::ZERO;
    write_receipt(
        &directory.join("unexpected-parameters.receipt"),
        &Receipt::new(InnerReceipt::Succinct(wrong_params), journal.clone()),
    )?;

    let fake = FakeReceipt::new(ReceiptClaim::ok(image_id, journal.clone()));
    write_receipt(
        &directory.join("unsupported-fake.receipt"),
        &Receipt::new(InnerReceipt::Fake(fake), journal),
    )?;
    Ok(())
}

fn write_claim_controls(directory: &Path, seal: &[u32], image_id: Digest) -> Result<()> {
    for size in [0, 64, 65] {
        let journal: Vec<u8> = (0..size).collect();
        let claim = ReceiptClaim::ok(image_id, journal).digest();
        let halves = claim
            .as_bytes()
            .chunks_exact(2)
            .map(|pair| u16::from_le_bytes([pair[0], pair[1]]))
            .map(|half| BabyBearElem::new(u32::from(half)).as_u32_montgomery());
        let words = seal[..16].iter().copied().chain(halves);
        write_words(&directory.join(format!("claim-{size}.bin")), words)?;
    }
    Ok(())
}

fn write_transcript_controls(directory: &Path, seal: &[u32]) -> Result<()> {
    let suite = Poseidon2HashSuite::new_suite();
    for trace_po2 in [0, 4, 24] {
        let mut prefix = seal[..2180 / 4].to_vec();
        prefix[0] = 2013265920; // Largest canonical BabyBear word.
        prefix[32] = trace_po2;
        let mut iop = ReadIOP::new(&prefix, suite.rng.as_ref());
        let elements = iop.read_field_elem_slice::<BabyBearElem>(33)?;
        println!(
            "commitment-{trace_po2}={}",
            suite.hashfn.hash_elem_slice(elements)
        );
        if trace_po2 != 0 {
            let mut verifier = Verifier::new(CIRCUIT.get_taps(), &suite, &prefix);
            verifier.commit_circuit_info(&CircuitImpl::CIRCUIT_INFO);
            verifier.read_slice_with_po2(CircuitImpl::OUTPUT_SIZE)?;
            println!(
                "checkpoint-{trace_po2}={}",
                verifier.read_rng(1)[0].as_u32()
            );

            // Sample the full prefix in a fresh verifier with an unadvanced RNG.
            let mut verifier = Verifier::new(CIRCUIT.get_taps(), &suite, &prefix);
            verifier.commit_circuit_info(&CircuitImpl::CIRCUIT_INFO);
            verifier.read_slice_with_po2(CircuitImpl::OUTPUT_SIZE)?;
            verifier.verify_group(REGISTER_GROUP_CODE)?;
            verifier.verify_group(REGISTER_GROUP_DATA)?;
            println!(
                "challenge-{trace_po2}={}",
                verifier.read_rng(CircuitImpl::MIX_SIZE)[0].as_u32()
            );
        }
        write_words(&directory.join(format!("prefix-{trace_po2}.bin")), prefix)?;
    }
    Ok(())
}

fn main() -> Result<()> {
    let args: Vec<_> = env::args_os().skip(1).collect();
    let [first, second, image_id, directory] = args.as_slice() else {
        bail!("usage: acceptance_fixtures RECEIPT_A RECEIPT_B IMAGE_ID EXISTING_OUTPUT_DIRECTORY");
    };
    let directory = Path::new(directory);
    let image_id = Digest::from_hex(image_id.to_str().context("expected an image ID in hex")?)?;
    let sources = [Path::new(first), Path::new(second)];
    let receipt = read_receipt(sources[0])?;
    let other = read_receipt(sources[1])?;
    write_statement_controls(directory, sources, [&receipt, &other])?;
    let seal = &receipt.inner.succinct()?.seal;
    write_profile_controls(directory, &receipt, image_id)?;
    write_claim_controls(directory, seal, image_id)?;
    write_transcript_controls(directory, seal)
}
