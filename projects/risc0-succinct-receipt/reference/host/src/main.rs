use std::{
    env, fs,
    io::{Cursor, Read},
    path::Path,
};

use anyhow::{bail, ensure, Context, Result};
use bincode::Options;
use hex::FromHex;
use risc0_binfmt::ProgramBinary;
use risc0_zkvm::{
    sha::{Digest, Digestible},
    Receipt, SuccinctReceiptVerifierParameters, VerifierContext,
};

const SUITE: &str = "poseidon2";
const PARAMETERS: &str = "f57f355f816d73b9c94cf5c63baa6c70a45fff10cfe3f298a9c2508dc4a06ae8";
const MAX_RECEIPT_BYTES: u64 = 512 * 1024;
const MAX_JOURNAL_BYTES: usize = 64;
const SEAL_OUTPUT_WORDS: usize = 32;

fn read_receipt(path: &Path) -> Result<Receipt> {
    let mut bytes = Vec::new();
    fs::File::open(path)?
        .take(MAX_RECEIPT_BYTES + 1)
        .read_to_end(&mut bytes)?;
    ensure!(
        bytes.len() as u64 <= MAX_RECEIPT_BYTES,
        "receipt exceeds the profile size limit"
    );
    let mut cursor = Cursor::new(bytes.as_slice());
    let receipt = bincode::DefaultOptions::new()
        .with_fixint_encoding()
        .with_limit(MAX_RECEIPT_BYTES)
        .deserialize_from(&mut cursor)
        .context("decode the RISC Zero bincode receipt")?;
    ensure!(
        cursor.position() == bytes.len() as u64,
        "trailing receipt bytes"
    );
    Ok(receipt)
}

fn verify(path: &Path, expected_image_id: &str, expected_journal: &str) -> Result<()> {
    let image_id: Digest = Digest::from_hex(expected_image_id).context("parse image ID")?;
    ensure!(
        expected_journal.len() <= MAX_JOURNAL_BYTES * 2,
        "expected journal exceeds the profile size limit"
    );
    let journal = hex::decode(expected_journal).context("parse expected journal hex")?;
    let receipt = read_receipt(path)?;
    let succinct = receipt
        .inner
        .succinct()
        .context("expected a succinct STARK receipt")?;
    let params = SuccinctReceiptVerifierParameters::default();
    let expected_params: Digest = Digest::from_hex(PARAMETERS)?;
    ensure!(
        params.digest() == expected_params,
        "verifier parameter pin mismatch"
    );
    ensure!(succinct.hashfn == SUITE, "expected Poseidon2 suite");
    ensure!(
        succinct.verifier_parameters == expected_params,
        "receipt parameter pin mismatch"
    );
    ensure!(
        receipt.journal.bytes == journal,
        "unexpected public journal bytes"
    );

    let seal_output = succinct
        .seal
        .get(..SEAL_OUTPUT_WORDS)
        .context("missing seal globals")?;
    let mut suites = VerifierContext::default_hash_suites();
    suites.retain(|name, _| name == SUITE);
    let context = VerifierContext::empty()
        .with_suites(suites)
        .with_succinct_verifier_parameters(params);
    receipt
        .verify_with_context(&context, image_id)
        .context("verify succinct STARK and claim")?;

    let output_bytes: Vec<u8> = seal_output
        .iter()
        .flat_map(|word| word.to_le_bytes())
        .collect();
    println!("seal_output_hex={}", hex::encode(output_bytes));
    println!("claim_digest_hex={}", succinct.claim.digest());
    println!("seal_bytes={}", succinct.seal_size());
    Ok(())
}

fn pack_guest(input: &Path, output: &Path) -> Result<()> {
    let elf = fs::read(input)?;
    let program = ProgramBinary::new(&elf, risc0_zkos_v1compat::V1COMPAT_ELF);
    let image_id = program.compute_image_id()?;
    fs::write(output, program.encode())?;
    println!("{image_id}");
    Ok(())
}

fn main() -> Result<()> {
    let args: Vec<_> = env::args().skip(1).collect();
    match args.as_slice() {
        [command, receipt, image_id, journal] if command == "verify" => {
            verify(Path::new(receipt), image_id, journal)
        }
        [command, elf, output] if command == "pack-guest" => {
            pack_guest(Path::new(elf), Path::new(output))
        }
        _ => bail!("usage: fourthgraph-risc0-receipt verify RECEIPT IMAGE_ID JOURNAL_HEX | pack-guest ELF OUTPUT"),
    }
}
