//! Derive the public statement, export the official witness, and verify the Groth16 receipt.

use std::{
    env,
    error::Error,
    fs::{File, OpenOptions},
    io::{Read, Write},
    path::Path,
    process::Command,
    time::Instant,
};

use bincode::Options;
use risc0_binfmt::Digestible;
use risc0_groth16::{prove::to_json, ProofJson, Seal};
use risc0_zkvm::{
    sha::{Digest, Impl, Sha256},
    ApiClient, Asset, AssetRequest, Groth16Receipt, Groth16ReceiptVerifierParameters, InnerReceipt,
    ProverOpts, Receipt, ReceiptClaim,
};

type Result<T> = std::result::Result<T, Box<dyn Error>>;
const MAX_RECEIPT_BYTES: u64 = 2 * 1024 * 1024;
const MAX_PROOF_JSON_BYTES: u64 = 64 * 1024;
// RISC Zero 3.0.6's published identity seal format has exactly this many u32 words.
const IDENTITY_SEAL_WORDS: usize = 55_667;

fn read_bounded(path: &Path, limit: u64) -> Result<Vec<u8>> {
    let mut bytes = Vec::new();
    File::open(path)?.take(limit + 1).read_to_end(&mut bytes)?;
    if bytes.len() as u64 > limit {
        return Err(format!("{} exceeds its byte limit", path.display()).into());
    }
    Ok(bytes)
}

fn write_new(path: &Path, bytes: &[u8]) -> Result<()> {
    OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(path)?
        .write_all(bytes)?;
    Ok(())
}

fn codec() -> impl Options {
    bincode::DefaultOptions::new()
        .with_fixint_encoding()
        .with_limit(MAX_RECEIPT_BYTES)
        .reject_trailing_bytes()
}

fn authenticate_source(image_path: &Path, source: &Path) -> Result<(Digest, Receipt, Digest)> {
    let image: [u8; 32] = read_bounded(image_path, 32)?
        .try_into()
        .map_err(|_| "expected a 32-byte approved guest image ID")?;
    let image = Digest::from(image);
    let source = read_bounded(source, MAX_RECEIPT_BYTES)?;
    let receipt: Receipt = codec().deserialize(&source)?;
    receipt.inner.succinct()?;
    receipt.verify(image)?;
    Ok((image, receipt, *Impl::hash_bytes(&source)))
}

// The SDK consumes each 16-byte digest half (and the full control ID) as
// little-endian. Display 32-byte big-endian scalars for verifier adapters.
fn scalar_hex(little_endian: &[u8]) -> String {
    let mut big_endian = [0u8; 32];
    for (out, byte) in big_endian.iter_mut().rev().zip(little_endian) {
        *out = *byte;
    }
    Digest::from(big_endian).to_string()
}

fn statement(image: &Path, expected_journal: &Path, source: &Path) -> Result<()> {
    let (image, receipt, source_sha256) = authenticate_source(image, source)?;
    let journal = read_bounded(expected_journal, MAX_RECEIPT_BYTES)?;
    if receipt.journal.bytes != journal {
        return Err("source receipt journal differs from the expected statement".into());
    }
    let journal_sha256 = *Impl::hash_bytes(&journal);
    let claim = ReceiptClaim::ok(image, journal).digest::<Impl>();
    if receipt.inner.succinct()?.claim.digest::<Impl>() != claim {
        return Err("source receipt does not carry the expected successful claim".into());
    }

    let params = Groth16ReceiptVerifierParameters::default();
    let (root_lo, root_hi) = params.control_root.as_bytes().split_at(16);
    let (claim_lo, claim_hi) = claim.as_bytes().split_at(16);
    let public_inputs = [
        scalar_hex(root_lo),
        scalar_hex(root_hi),
        scalar_hex(claim_lo),
        scalar_hex(claim_hi),
        scalar_hex(params.bn254_control_id.as_bytes()),
    ];
    let report = serde_json::json!({
        "schema": "4thgraph.risc0-groth16-statement/1",
        "risc0_zkvm": "3.1.0",
        "risc0_groth16": "3.0.6",
        "source_receipt_sha256": source_sha256.to_string(),
        "image_id": image.to_string(),
        "journal_bytes": receipt.journal.bytes.len(),
        "journal_sha256": journal_sha256.to_string(),
        "claim_digest": claim.to_string(),
        "verifier_parameters_digest": params.digest::<Impl>().to_string(),
        "verifying_key_digest": params.verifying_key.digest::<Impl>().to_string(),
        "control_root": params.control_root.to_string(),
        "bn254_control_id": params.bn254_control_id.to_string(),
        "public_inputs_be_hex": public_inputs,
    });
    println!("{}", serde_json::to_string_pretty(&report)?);
    Ok(())
}

fn export(engine: &Path, image: &Path, source: &Path, output: &Path) -> Result<()> {
    let (_, receipt, _) = authenticate_source(image, source)?;
    let version = Command::new(engine).arg("--version").output()?;
    if !version.status.success()
        || std::str::from_utf8(&version.stdout)?.trim() != "risc0-r0vm 3.1.0"
    {
        return Err("expected the official RISC Zero 3.1.0 r0vm executable".into());
    }
    let succinct = receipt.inner.succinct()?;
    let asset = Asset::Inline(bincode::serialize(succinct)?.into());
    let started = Instant::now();
    let identity = ApiClient::new_sub_process(engine)?.identity_p254(
        &ProverOpts::succinct().with_dev_mode(false),
        asset,
        AssetRequest::Inline,
    )?;
    let identity_ms = started.elapsed().as_millis();
    if identity.hashfn != "poseidon_254"
        || identity.claim.digest::<Impl>() != succinct.claim.digest::<Impl>()
    {
        return Err("identity proof does not match the approved source claim or hash suite".into());
    }
    let seal = identity.get_seal_bytes();
    if seal.len() != IDENTITY_SEAL_WORDS * 4 {
        return Err("unexpected length for the pinned Poseidon254 identity seal".into());
    }
    let input = to_json(&seal)?;
    write_new(output, input.as_bytes())?;
    println!(
        "{{\"identity_ms\":{identity_ms},\"identity_seal_bytes\":{},\"input_json_bytes\":{}}}",
        seal.len(),
        input.len()
    );
    Ok(())
}

fn import(image: &Path, source: &Path, proof: &Path, output: &Path) -> Result<()> {
    let (image, original, _) = authenticate_source(image, source)?;
    let proof: ProofJson = serde_json::from_slice(&read_bounded(proof, MAX_PROOF_JSON_BYTES)?)?;
    let seal = Seal::try_from(proof)?.to_vec();
    let seal_bytes = seal.len();
    let receipt = Receipt::new(
        InnerReceipt::Groth16(Groth16Receipt::new(
            seal,
            original.inner.succinct()?.claim.clone(),
            Groth16ReceiptVerifierParameters::default().digest::<Impl>(),
        )),
        original.journal.bytes,
    );
    let started = Instant::now();
    receipt.verify(image)?;
    let verify_us = started.elapsed().as_micros();
    let encoded = codec().serialize(&receipt)?;
    write_new(output, &encoded)?;
    println!(
        "{{\"seal_bytes\":{seal_bytes},\"journal_bytes\":{},\"receipt_bytes\":{},\"verify_us\":{verify_us}}}",
        receipt.journal.bytes.len(),
        encoded.len()
    );
    Ok(())
}

fn main() -> Result<()> {
    let args: Vec<_> = env::args_os().skip(1).collect();
    match args.as_slice() {
        [operation, image, journal, source] if operation == "statement" => {
            statement(Path::new(image), Path::new(journal), Path::new(source))
        }
        [operation, engine, image, source, output] if operation == "export" => export(
            Path::new(engine),
            Path::new(image),
            Path::new(source),
            Path::new(output),
        ),
        [operation, image, source, proof, output] if operation == "import" => import(
            Path::new(image),
            Path::new(source),
            Path::new(proof),
            Path::new(output),
        ),
        _ => Err(concat!(
            "usage: groth16-wrap statement APPROVED_GUEST_ID EXPECTED_JOURNAL STARK_RECEIPT",
            " | groth16-wrap export R0VM APPROVED_GUEST_ID STARK_RECEIPT INPUT_JSON",
            " | groth16-wrap import APPROVED_GUEST_ID STARK_RECEIPT PROOF_JSON OUTPUT_RECEIPT"
        )
        .into()),
    }
}
