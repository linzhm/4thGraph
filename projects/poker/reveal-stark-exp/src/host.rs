use std::{env, fs, time::Instant};

use bincode::Options;

use risc0_zkvm::{
    ExecutorEnv, InnerReceipt, ProverOpts, Receipt, compute_image_id, default_executor,
    default_prover,
};

use crate::reveal::{self, REQUEST, STATEMENT};

type HostResult = Result<(), Box<dyn std::error::Error>>;

fn request(path: &str) -> Result<[u8; REQUEST], Box<dyn std::error::Error>> {
    fs::read(path)?
        .try_into()
        .map_err(|_| "wrong reveal request length".into())
}

fn check_journal(journal: &[u8], expected: &[u8]) -> HostResult {
    if expected.len() != STATEMENT || journal != expected {
        return Err("public journal differs from the expected Forth statement".into());
    }
    Ok(())
}

fn verify(receipt: &Receipt, image: risc0_zkvm::sha::Digest, expected: &[u8]) -> HostResult {
    let kind = match &receipt.inner {
        InnerReceipt::Composite(_) => "composite",
        InnerReceipt::Succinct(_) => "succinct",
        _ => return Err("expected a real STARK receipt".into()),
    };
    let started = Instant::now();
    receipt.verify(image)?;
    check_journal(&receipt.journal.bytes, expected)?;
    println!(
        "kind={kind} verification_ms={:.3} journal_bytes={}",
        started.elapsed().as_secs_f64() * 1e3,
        receipt.journal.bytes.len()
    );
    Ok(())
}

fn read_receipt(path: &str) -> Result<Receipt, Box<dyn std::error::Error>> {
    let bytes = fs::read(path)?;
    Ok(bincode::DefaultOptions::new()
        .with_fixint_encoding()
        .with_limit(bytes.len() as u64)
        .reject_trailing_bytes()
        .deserialize(&bytes)?)
}

pub fn run() -> HostResult {
    let args: Vec<String> = env::args().skip(1).collect();
    match args.as_slice() {
        [mode, elf, out] if mode == "pack" => {
            let user = fs::read(elf)?;
            let program = risc0_binfmt::ProgramBinary::new(&user, risc0_zkos_v1compat::V1COMPAT_ELF);
            let encoded = program.encode();
            println!("image_id={} program_bytes={}", program.compute_image_id()?, encoded.len());
            fs::write(out, encoded)?;
        }
        [mode, input, statement] if mode == "check" => {
            let got = reveal::check(&request(input)?)?;
            check_journal(&got, &fs::read(statement)?)?;
            println!("accepted native six-share opening");
        }
        [mode, elf, input, statement] if mode == "execute" => {
            let executor = ExecutorEnv::builder().write_slice(&request(input)?).build()?;
            let start = Instant::now();
            let session = default_executor().execute(executor, &fs::read(elf)?)?;
            check_journal(&session.journal.bytes, &fs::read(statement)?)?;
            println!("execute_ms={:.3} segments={} cycles={}", start.elapsed().as_secs_f64() * 1e3,
                     session.segments.len(), session.cycles());
        }
        [mode, elf, input, statement, proof, segments] if mode == "prove" => {
            if env::var_os("RISC0_DEV_MODE").is_some() { return Err("unset RISC0_DEV_MODE".into()); }
            let executor = ExecutorEnv::builder().write_slice(&request(input)?)
                .segment_limit_po2(segments.parse()?).build()?;
            let elf = fs::read(elf)?;
            let expected = fs::read(statement)?;
            let image = compute_image_id(&elf)?;
            let opts = ProverOpts::composite();
            let started = Instant::now();
            let info = default_prover().prove_with_opts(executor, &elf, &opts)?;
            let prove_ms = started.elapsed().as_secs_f64() * 1e3;
            verify(&info.receipt, image, &expected)?;
            let receipt = bincode::serialize(&info.receipt)?;
            fs::write(proof, &receipt)?;
            println!("prove_ms={prove_ms:.3} bytes={} seal_bytes={} image_id={image} segments={} user_cycles={} total_cycles={}",
                     receipt.len(), info.receipt.seal_size(), info.stats.segments, info.stats.user_cycles, info.stats.total_cycles);
        }
        [mode, elf, statement, proof, destination] if mode == "compress" => {
            let input = read_receipt(proof)?;
            let image = compute_image_id(&fs::read(elf)?)?;
            let expected = fs::read(statement)?;
            verify(&input, image, &expected)?;
            let start = Instant::now();
            let output = default_prover().compress(&ProverOpts::succinct(), &input)?;
            let ms = start.elapsed().as_secs_f64() * 1e3;
            verify(&output, image, &expected)?;
            let encoded = bincode::serialize(&output)?;
            fs::write(destination, &encoded)?;
            println!("compress_ms={ms:.3} bytes={} seal_bytes={}", encoded.len(), output.seal_size());
        }
        [mode, elf, statement, proof] if mode == "check-tampered-journal" => {
            // Exercise the seal verification with a self-consistent forged
            // public journal and expected statement in the test harness.
            let mut receipt = read_receipt(proof)?;
            let changed = fs::read(statement)?;
            receipt.journal.bytes.clone_from(&changed);
            verify(&receipt, compute_image_id(&fs::read(elf)?)?, &changed)?;
        }
        [mode, elf, statement, proof] if mode == "verify" => {
            let receipt = read_receipt(proof)?;
            verify(&receipt, compute_image_id(&fs::read(elf)?)?, &fs::read(statement)?)?;
        }
        _ => return Err("usage: pack GUEST_ELF PROGRAM | check INPUT STATEMENT | execute ELF INPUT STATEMENT | prove ELF INPUT STATEMENT RECEIPT SEGMENT_LOG2 | verify ELF STATEMENT RECEIPT | compress ELF STATEMENT RECEIPT OUT".into()),
    }
    Ok(())
}
