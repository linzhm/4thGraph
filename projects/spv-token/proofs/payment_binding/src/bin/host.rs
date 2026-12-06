use std::error::Error;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::time::Instant;

use bincode::Options;
use demo70_payment_binding::{bind, Claim, Parameters};
use hex::FromHex;
use risc0_binfmt::{compute_image_id, ProgramBinary};
use risc0_zkos_v1compat::V1COMPAT_ELF;
use risc0_zkvm::{default_executor, default_prover, sha::Digest, ExecutorEnv, ProverOpts, Receipt};
use serde_json::json;

fn codec() -> impl Options {
    bincode::DefaultOptions::new()
        .with_fixint_encoding()
        .reject_trailing_bytes()
        .with_limit(32 * 1024 * 1024)
}

fn verify(image: Digest, expected: &Claim, receipt: &Receipt) -> Result<(), Box<dyn Error>> {
    receipt.verify(image)?;
    if receipt.journal.decode::<Claim>()? != *expected {
        return Err("receipt does not bind the locally expected payment statement".into());
    }
    Ok(())
}

fn run(args: &[String]) -> Result<(), Box<dyn Error>> {
    match args {
        [mode, image, expected, packet] if mode == "verify" => {
            let image = Digest::from_hex(image)?;
            let expected: Claim = serde_json::from_slice(&fs::read(expected)?)?;
            let receipt: Receipt = codec().deserialize(&fs::read(packet)?)?;
            verify(image, &expected, &receipt)?;
            println!("{}", json!({"scope": "payment-wire-and-forkid-binding", "verified": true}));
        }
        [mode, raw, parameters, expected] if mode == "host-check" => {
            let parameters: Parameters = serde_json::from_slice(&fs::read(parameters)?)?;
            let expected: Claim = serde_json::from_slice(&fs::read(expected)?)?;
            if bind(&fs::read(raw)?, &parameters)? != expected {
                return Err("wire hash or ForkID digest differs from the independent BSV fixture".into());
            }
            println!("{}", json!({"host_validation": "verified"}));
        }
        [mode, elf, raw, parameters, expected, out] if mode == "prove" => {
            prove(elf, raw, parameters, expected, out)?;
        }
        [mode, elf, raw, parameters, expected] if mode == "execute" => {
            execute(elf, raw, parameters, expected)?;
        }
        _ => return Err("use host-check TX PARAMS EXPECTED, execute GUEST TX PARAMS EXPECTED, prove GUEST TX PARAMS EXPECTED RECEIPT, or verify IMAGE EXPECTED RECEIPT".into()),
    }
    Ok(())
}

fn prepare(
    elf: &str,
    raw: &str,
    parameters: &str,
    expected: &str,
) -> Result<(Vec<u8>, ExecutorEnv<'static>, Claim, usize), Box<dyn Error>> {
    let raw = fs::read(raw)?;
    let parameters: Parameters = serde_json::from_slice(&fs::read(parameters)?)?;
    let expected: Claim = serde_json::from_slice(&fs::read(expected)?)?;
    let program = ProgramBinary::new(&fs::read(elf)?, V1COMPAT_ELF).encode();
    let mut builder = ExecutorEnv::builder();
    builder
        .write(&parameters)?
        .write(&u32::try_from(raw.len())?)?
        .write_slice(&raw);
    Ok((program, builder.build()?, expected, raw.len()))
}

fn execute(elf: &str, raw: &str, parameters: &str, expected: &str) -> Result<(), Box<dyn Error>> {
    let (program, env, expected, wire_bytes) = prepare(elf, raw, parameters, expected)?;
    let id = compute_image_id(&program)?;
    let start = Instant::now();
    let info = default_executor().execute(env, &program)?;
    if info.journal.decode::<Claim>()? != expected {
        return Err(
            "guest execution does not bind the independently computed payment statement".into(),
        );
    }
    println!(
        "{}",
        json!({"scope": "payment-wire-and-forkid-binding", "proof_generated": false,
        "guest_image_id": id.to_string(), "wire_bytes": wire_bytes, "segments": info.segments.len(),
        "execute_seconds": start.elapsed().as_secs_f64(),
        "user_cycles": info.cycles(), "segment_log2": info.segments.iter().map(|item| item.po2).collect::<Vec<_>>()})
    );
    Ok(())
}

fn prove(
    elf: &str,
    raw: &str,
    parameters: &str,
    expected: &str,
    out: &str,
) -> Result<(), Box<dyn Error>> {
    let (program, env, expected, wire_bytes) = prepare(elf, raw, parameters, expected)?;
    let id = compute_image_id(&program)?;
    let start = Instant::now();
    let info = default_prover().prove_with_opts(env, &program, &ProverOpts::succinct())?;
    let elapsed = start.elapsed().as_secs_f64();
    verify(id, &expected, &info.receipt)?;
    let receipt = codec().serialize(&info.receipt)?;
    OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(out)?
        .write_all(&receipt)?;
    println!(
        "{}",
        json!({"scope": "payment-wire-and-forkid-binding", "proof_generated": true,
        "guest_image_id": id.to_string(), "wire_bytes": wire_bytes, "receipt_bytes": receipt.len(),
        "user_cycles": info.stats.user_cycles, "segments": info.stats.segments, "prove_seconds": elapsed})
    );
    Ok(())
}

fn main() {
    if let Err(error) = run(&std::env::args().skip(1).collect::<Vec<_>>()) {
        eprintln!("payment-binding: {error}");
        std::process::exit(1);
    }
}
