use std::{
    fs,
    io::{Cursor, Read},
    path::Path,
};

use anyhow::{ensure, Context, Result};
use bincode::Options;
use risc0_zkvm::Receipt;

pub const SUITE: &str = "poseidon2";
pub const PARAMETERS: &str = "f57f355f816d73b9c94cf5c63baa6c70a45fff10cfe3f298a9c2508dc4a06ae8";
pub const SEAL_OUTPUT_WORDS: usize = 32;
const MAX_RECEIPT_BYTES: u64 = 512 * 1024;

pub fn read_receipt(path: &Path) -> Result<Receipt> {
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
