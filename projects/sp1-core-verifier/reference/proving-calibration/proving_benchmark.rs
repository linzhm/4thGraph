//! CPU-only timing of the two native SP1 proof modes for the archived guest.
use std::{env, fs, io::Write, path::Path, time::Instant};

use anyhow::{ensure, Context, Result};
use bincode::Options;
use serde_json::{json, Value};
use sp1_primitives::io::sha256_hash;
use sp1_sdk::{
    HashableKey, Prover, ProverClient, SP1Proof, SP1ProofWithPublicValues, SP1Stdin,
    SP1_CIRCUIT_VERSION,
};

const ELF: &[u8] = include_bytes!("fourthgraph-fibonacci.elf");
const MAX_RECEIPT_BYTES: u64 = 8 << 20;

fn emit(row: Value) -> Result<()> {
    let mut stdout = std::io::stdout().lock();
    serde_json::to_writer(&mut stdout, &row)?;
    writeln!(stdout)?;
    stdout.flush()?;
    Ok(())
}

fn main() -> Result<()> {
    let began = Instant::now();
    let args: Vec<_> = env::args().skip(1).collect();
    ensure!(args.len() == 4, "usage: MODE INPUT SAMPLES OUTPUT_DIR");
    let mode = args[0].as_str();
    ensure!(matches!(mode, "core" | "compressed"), "unsupported proving mode");
    let input: u32 = args[1].parse()?;
    let expected = match input {
        10 => "0a0000003700000059000000",
        11 => "0b0000005900000090000000",
        _ => anyhow::bail!("expected a pinned Fibonacci input"),
    };
    let count: u32 = args[2].parse()?;
    ensure!((1..=3).contains(&count), "sample count must be 1 through 3");
    ensure!(env::var_os("FRI_QUERIES").is_none(), "expected pinned SDK FRI defaults");
    let path = Path::new(&args[3]);
    fs::create_dir(path)?;

    emit(json!({"event":"start","pid":std::process::id()}))?;
    let start = Instant::now();
    let client = ProverClient::builder().cpu().build();
    let init_s = start.elapsed().as_secs_f64();
    let start = Instant::now();
    let (pk, vk) = client.setup(ELF);
    let setup_s = start.elapsed().as_secs_f64();
    emit(json!({
        "event":"setup", "client_init_s":init_s, "program_setup_s":setup_s,
        "elf_sha256":hex::encode(sha256_hash(ELF)), "program_vk_hash_u32":vk.hash_u32(),
    }))?;

    let mut stdin = SP1Stdin::new();
    stdin.write(&input);
    for index in 0..count {
        emit(json!({"event":"proving","index":index}))?;
        let start = Instant::now();
        let builder = client.prove(&pk, &stdin)
            .shard_size(1 << 16)
            .shard_batch_size(1)
            .cycle_limit(8192);
        let proof = if mode == "core" { builder.core().run()? } else { builder.compressed().run()? };
        let prove_s = start.elapsed().as_secs_f64();
        let receipt_path = path.join(format!("sample-{index}.bin"));
        let start = Instant::now();
        proof.save(&receipt_path)?;
        let serialize_write_s = start.elapsed().as_secs_f64();
        let first_receipt_s = (index == 0).then(|| began.elapsed().as_secs_f64());
        drop(proof);
        let receipt_bytes = receipt_path.metadata()?.len();
        ensure!(receipt_bytes <= MAX_RECEIPT_BYTES, "receipt exceeds the 8 MiB readback bound");

        emit(json!({"event":"readback","index":index,"prove_s":prove_s,"receipt_bytes":receipt_bytes}))?;
        let start = Instant::now();
        let encoded = fs::read(&receipt_path)?;
        let proof: SP1ProofWithPublicValues = bincode::DefaultOptions::new()
            .with_fixint_encoding()
            .reject_trailing_bytes()
            .with_limit(MAX_RECEIPT_BYTES)
            .deserialize(&encoded)
            .context("strictly decode the saved native envelope")?;
        let read_decode_s = start.elapsed().as_secs_f64();
        ensure!(proof.sp1_version == SP1_CIRCUIT_VERSION && proof.tee_proof.is_none(), "wrong native envelope");
        let public = hex::encode(proof.public_values.as_slice());
        ensure!(public == expected, "public values differ from the pinned statement");
        match (&proof.proof, mode) {
            (SP1Proof::Core(shards), "core") => ensure!(shards.len() == 1, "expected a single Core shard"),
            (SP1Proof::Compressed(_), "compressed") => (),
            _ => anyhow::bail!("SDK returned the wrong proof variant"),
        }
        let start = Instant::now();
        client.verify(&proof, &vk)?;
        let verify_s = start.elapsed().as_secs_f64();
        emit(json!({
            "event":"verified", "index":index, "prove_s":prove_s,
            "serialize_write_s":serialize_write_s, "read_decode_s":read_decode_s, "verify_s":verify_s,
            "first_receipt_s":first_receipt_s,
            "first_verified_s":(index == 0).then(|| began.elapsed().as_secs_f64()),
            "receipt_bytes":receipt_bytes, "receipt_sha256":hex::encode(sha256_hash(&encoded)),
            "proof_mode":mode, "circuit_version":proof.sp1_version, "public_values_hex":public,
        }))?;
    }
    Ok(())
}
