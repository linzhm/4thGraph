#![no_main]

use risc0_zkvm::guest::env;
use risc0_zkvm::sha::{Digest, Impl, Sha256};

risc0_zkvm::guest::entry!(main);

fn main() {
    let mut size = [0; 4];
    env::read_slice(&mut size);
    let size = u32::from_le_bytes(size) as usize;
    assert!(size <= colorroot_lineage::MAX_WITNESS_BYTES);
    let mut body = vec![0; size];
    env::read_slice(&mut body);

    let hash = |data: &[u8]| Impl::hash_bytes(data).as_bytes().try_into().unwrap();
    let digest = colorroot_lineage::prove_renewal(&body, hash, |image, journal| {
        let image = Digest::try_from(image.as_slice()).map_err(|_| "invalid predecessor image ID")?;
        env::verify(image, journal).map_err(|_| "invalid predecessor receipt")
    })
    .expect("invalid ColorRoot renewal");
    env::commit_slice(&digest);
}
