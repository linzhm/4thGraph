//! Produce and verify off-chain receipts for direct auction ancestry.

use crate::profile::{self, transition, State, JOURNAL_BYTES, MAX_SOURCE_WITNESS};
use bincode::Options;
use risc0_binfmt::ProgramBinary;
use risc0_zkos_v1compat::V1COMPAT_ELF;
use risc0_zkvm::{
    sha::{Digest, Digestible},
    ExecutorEnv, ExternalProver, Groth16Receipt, Groth16ReceiptVerifierParameters, InnerReceipt,
    MaybePruned, Prover, ProverOpts, Receipt, ReceiptClaim,
};
use std::{env, fs, io::Read, path::Path, time::Instant};

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
const INPUT_LIMIT: u64 = 16 * 1024 * 1024;
const SEAL_BYTES: usize = 256;

fn codec() -> impl Options {
    bincode::DefaultOptions::new()
        .with_fixint_encoding()
        .reject_trailing_bytes()
        .with_limit(INPUT_LIMIT)
}

pub(super) fn read_bounded(path: &Path, limit: u64) -> Result<Vec<u8>> {
    let mut bytes = Vec::new();
    fs::File::open(path)?
        .take(limit + 1)
        .read_to_end(&mut bytes)?;
    if bytes.len() as u64 > limit {
        return Err(format!("{} exceeds its byte limit", path.display()).into());
    }
    Ok(bytes)
}

pub(super) fn read_exact<const N: usize>(path: &Path) -> Result<[u8; N]> {
    read_bounded(path, N as u64)?
        .try_into()
        .map_err(|_| format!("{} must contain {N} bytes", path.display()).into())
}

pub(super) fn program(elf: &Path) -> Result<(Vec<u8>, Digest)> {
    let bytes = read_bounded(elf, INPUT_LIMIT)?;
    let program = ProgramBinary::new(&bytes, V1COMPAT_ELF);
    Ok((program.encode(), program.compute_image_id()?))
}

pub(super) fn read_receipt(path: &Path) -> Result<Receipt> {
    Ok(codec().deserialize(&read_bounded(path, INPUT_LIMIT)?)?)
}

fn journal_state(image: Digest, journal: &[u8; JOURNAL_BYTES]) -> Result<State> {
    let state = State::from_journal(journal)?;
    if profile::image(&state) != *image.as_bytes() {
        return Err("source journal uses a different guest image".into());
    }
    Ok(state)
}

fn authenticate(receipt: &Receipt, image: Digest, expected: &[u8; JOURNAL_BYTES]) -> Result<()> {
    if receipt.journal.bytes.as_slice() != expected {
        return Err("receipt journal differs from the expected source statement".into());
    }
    journal_state(image, expected)?;
    receipt.verify(image)?;
    Ok(())
}

fn replay(image: Digest, witness: &[u8], previous: Option<State>) -> Result<[u8; JOURNAL_BYTES]> {
    let mut input = witness;
    let state = transition(image.into(), &mut input, previous)?;
    if !input.is_empty() {
        return Err("unconsumed direct auction source witness".into());
    }
    Ok(state.journal())
}

fn prove(
    engine: &Path,
    elf: &Path,
    witness: &Path,
    prior: Option<&Path>,
    output: &Path,
) -> Result<()> {
    if output.try_exists()? {
        return Err("choose a new receipt directory".into());
    }
    let (program, image) = program(elf)?;
    let witness = read_bounded(witness, MAX_SOURCE_WITNESS as u64)?;
    let prior = prior.map(read_receipt).transpose()?;
    let previous = prior
        .as_ref()
        .map(|receipt| -> Result<State> {
            receipt.inner.succinct()?;
            receipt.verify(image)?;
            journal_state(image, receipt.journal.bytes.as_slice().try_into()?)
        })
        .transpose()?;
    let journal = replay(image, &witness, previous)?;
    eprintln!(
        "Direct auction witness checked ({} bytes). Proving with {}",
        witness.len(),
        engine.display()
    );

    let mut environment = ExecutorEnv::builder();
    if let Some(receipt) = prior {
        environment
            .write_slice(&[1u8])
            .write_slice(&receipt.journal.bytes)
            .add_assumption(receipt);
    } else {
        environment
            .write_slice(&[0u8])
            .write_slice(image.as_bytes());
    }
    environment
        .write_slice(&u32::try_from(witness.len())?.to_le_bytes())
        .write_slice(&witness);
    prove_prepared(
        engine,
        &program,
        image,
        &journal,
        environment.build()?,
        witness.len(),
        output,
    )
}

pub(super) fn prove_prepared(
    engine: &Path,
    program: &[u8],
    image: Digest,
    journal: &[u8; JOURNAL_BYTES],
    environment: ExecutorEnv<'_>,
    witness_len: usize,
    output: &Path,
) -> Result<()> {
    if output.try_exists()? {
        return Err("choose a new receipt directory".into());
    }
    let started = Instant::now();
    let result = ExternalProver::new("yns-direct-auction-source", engine).prove_with_opts(
        environment,
        program,
        &ProverOpts::succinct().with_dev_mode(false),
    )?;
    let prove_ms = started.elapsed().as_millis();
    let started = Instant::now();
    authenticate(&result.receipt, image, journal)?;
    let verify_us = started.elapsed().as_micros();
    let receipt = codec().serialize(&result.receipt)?;
    if receipt.len() as u64 > INPUT_LIMIT {
        return Err("serialized receipt exceeds its byte limit".into());
    }
    fs::create_dir(output)?;
    fs::write(output.join("image-id.bin"), image.as_bytes())?;
    fs::write(output.join("confirmation.journal"), journal)?;
    fs::write(output.join("confirmation.receipt"), &receipt)?;
    println!(
        "witness_bytes={} receipt_bytes={} journal_bytes={} segments={} user_cycles={} prove_ms={} verify_us={}",
        witness_len,
        receipt.len(),
        journal.len(),
        result.stats.segments,
        result.stats.user_cycles,
        prove_ms,
        verify_us
    );
    Ok(())
}

fn verify_compact(
    image: Digest,
    journal: &[u8; JOURNAL_BYTES],
    seal: [u8; SEAL_BYTES],
) -> Result<()> {
    let claim = ReceiptClaim::ok(image, journal.to_vec()).digest();
    let parameters = Groth16ReceiptVerifierParameters::default().digest();
    let proof = Groth16Receipt::new(seal.to_vec(), MaybePruned::Pruned(claim), parameters);
    let receipt = Receipt::new(InnerReceipt::Groth16(proof), journal.to_vec());
    authenticate(&receipt, image, journal)
}

pub fn main() -> Result<()> {
    let args = env::args_os().skip(1).collect::<Vec<_>>();
    match args.as_slice() {
        [command, elf] if command == "image" => {
            let (_, image) = program(Path::new(elf))?;
            for byte in image.as_bytes() {
                print!("{byte:02x}");
            }
            println!();
        }
        [command, elf, output] if command == "image-id" => {
            fs::write(output, program(Path::new(elf))?.1.as_bytes())?;
        }
        [command, image, witness, output] if command == "check" => {
            let image = Digest::from(read_exact::<32>(Path::new(image))?);
            let witness = read_bounded(Path::new(witness), MAX_SOURCE_WITNESS as u64)?;
            fs::write(output, replay(image, &witness, None)?)?;
        }
        [command, image, prior_journal, witness, output] if command == "check-next" => {
            let image = Digest::from(read_exact::<32>(Path::new(image))?);
            let prior = journal_state(image, &read_exact(Path::new(prior_journal))?)?;
            let witness = read_bounded(Path::new(witness), MAX_SOURCE_WITNESS as u64)?;
            fs::write(output, replay(image, &witness, Some(prior))?)?;
        }
        [command, engine, elf, input, output] if command == "prove" => {
            prove(
                Path::new(engine),
                Path::new(elf),
                Path::new(input),
                None,
                Path::new(output),
            )?;
        }
        [command, engine, elf, prior, input, output] if command == "extend" => {
            prove(
                Path::new(engine),
                Path::new(elf),
                Path::new(input),
                Some(Path::new(prior)),
                Path::new(output),
            )?;
        }
        [command, image, expected, receipt] if command == "verify" => {
            let image = Digest::from(read_exact::<32>(Path::new(image))?);
            let expected = read_exact(Path::new(expected))?;
            let receipt = read_receipt(Path::new(receipt))?;
            authenticate(&receipt, image, &expected)?;
        }
        [command, image, expected, receipt, output] if command == "compact" => {
            let image = Digest::from(read_exact::<32>(Path::new(image))?);
            let expected = read_exact(Path::new(expected))?;
            let receipt = read_receipt(Path::new(receipt))?;
            authenticate(&receipt, image, &expected)?;
            let proof = receipt.inner.groth16()?;
            let seal: [u8; SEAL_BYTES] = proof.seal.as_slice().try_into()?;
            verify_compact(image, &expected, seal)?;
            fs::write(output, seal)?;
        }
        [command, image, expected, seal] if command == "verify-compact" => {
            let image = Digest::from(read_exact::<32>(Path::new(image))?);
            let expected = read_exact(Path::new(expected))?;
            let seal = read_exact(Path::new(seal))?;
            verify_compact(image, &expected, seal)?;
        }
        _ => {
            return Err(concat!(
                "image ELF | image-id ELF OUT | check IMAGE WITNESS JOURNAL",
                " | check-next IMAGE PRIOR_JOURNAL WITNESS JOURNAL | prove R0VM ELF WITNESS NEW_DIR",
                " | extend R0VM ELF PRIOR_RECEIPT WITNESS NEW_DIR | verify IMAGE EXPECTED_JOURNAL RECEIPT",
                " | compact IMAGE EXPECTED_JOURNAL GROTH16_RECEIPT OUT",
                " | verify-compact IMAGE EXPECTED_JOURNAL SEAL"
            )
            .into());
        }
    }
    Ok(())
}
