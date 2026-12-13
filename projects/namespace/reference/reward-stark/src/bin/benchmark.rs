//! Compare transparent receipts against the exact public inputs of the Groth16 bench.
use bincode::Options;
use risc0_binfmt::ProgramBinary;
use risc0_zkos_v1compat::V1COMPAT_ELF;
use risc0_zkvm::{
    sha::Digest, ExecutorEnv, ExternalProver, InnerReceipt, Prover, ProverOpts, Receipt,
};
use sha2::{Digest as _, Sha256};
use std::{fs, path::Path, time::Instant};

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
fn codec() -> impl Options {
    bincode::DefaultOptions::new()
        .with_fixint_encoding()
        .reject_trailing_bytes()
        .with_limit(16 * 1024 * 1024)
}

fn verify(bytes: &[u8], image: Digest, expected: &[u8]) -> Result<()> {
    let receipt: Receipt = codec().deserialize(bytes)?;
    if !matches!(
        receipt.inner,
        InnerReceipt::Composite(_) | InnerReceipt::Succinct(_)
    ) {
        return Err("expected a STARK receipt".into());
    }
    receipt.verify(image)?;
    if expected.len() != 80 || receipt.journal.bytes != expected {
        return Err("distribution statement mismatch".into());
    }
    Ok(())
}

fn main() -> Result<()> {
    let args: Vec<_> = std::env::args().collect();
    if let [_, mode, id, journal, path] = args.as_slice() {
        if mode != "verify" {
            return Err("expected verify IMAGE_HEX STATEMENT RECEIPT".into());
        }
        verify(
            &fs::read(path)?,
            Digest::try_from(hex::decode(id)?.as_slice())?,
            &fs::read(journal)?,
        )?;
        println!("verified");
        return Ok(());
    }
    let [_, mode, engine, elf, sample, output] = args.as_slice() else {
        return Err("expected composite|succinct ENGINE ELF SAMPLE NEW_DIR".into());
    };
    let opts = match mode.as_str() {
        "composite" => ProverOpts::composite(),
        "succinct" => ProverOpts::succinct(),
        _ => return Err("unknown mode".into()),
    }
    .with_dev_mode(false);
    let output = Path::new(output);
    if output.try_exists()? {
        return Err("choose a new directory".into());
    }
    let raw = fs::read(sample)?;
    let rows = match raw.len() {
        450 => 7,
        1938 => 31,
        _ => return Err("expected fixed fixture".into()),
    };
    let mut journal = raw[..16].to_vec();
    let end = 16 + 28 * rows;
    journal.extend_from_slice(&Sha256::digest(&raw[16..end]));
    journal.extend_from_slice(&Sha256::digest(&raw[end..]));
    let guest = fs::read(elf)?;
    let program = ProgramBinary::new(&guest, V1COMPAT_ELF);
    let image = program.compute_image_id()?;
    let env = ExecutorEnv::builder()
        .write_slice(&(raw.len() as u32).to_le_bytes())
        .write_slice(&raw)
        .build()?;
    let start = Instant::now();
    let result = ExternalProver::new("namespace-reward-stark", Path::new(engine)).prove_with_opts(
        env,
        &program.encode(),
        &opts,
    )?;
    let bytes = codec().serialize(&result.receipt)?;
    let prove_ms = start.elapsed().as_millis();
    let kind = match result.receipt.inner {
        InnerReceipt::Composite(_) => "composite",
        InnerReceipt::Succinct(_) => "succinct",
        _ => return Err("unexpected proof type".into()),
    };
    assert_eq!(kind, mode);
    let mut times = Vec::new();
    for i in 0..105 {
        let start = Instant::now();
        verify(&bytes, image, &journal)?;
        if i >= 5 {
            times.push(start.elapsed().as_micros())
        }
    }
    times.sort_unstable();
    for offset in [8, 16, 48] {
        let mut other = journal.clone();
        other[offset] ^= 1;
        assert!(verify(&bytes, image, &other).is_err());
    }
    fs::create_dir(output)?;
    fs::write(output.join("receipt.bin"), &bytes)?;
    fs::write(output.join("statement.bin"), &journal)?;
    println!("kind={kind} image={image} rows={rows} sample_sha256={:x} cycles={} segments={} receipt_bytes={} journal_bytes={} prove_ms={prove_ms} median_us={} p95_us={}",Sha256::digest(&raw),result.stats.user_cycles,result.stats.segments,bytes.len(),journal.len(),(times[49]+times[50])/2,times[94]);
    Ok(())
}
