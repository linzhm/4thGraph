#![no_main]

use risc0_zkvm::guest::env;
use risc0_zkvm::sha::{Impl, Sha256};

risc0_zkvm::guest::entry!(main);

fn main() {
    let mut size = [0; 4];
    env::read_slice(&mut size);
    let size = u32::from_le_bytes(size) as usize;
    assert!(size <= colorroot_lineage::MAX_WITNESS_BYTES);
    let mut body = vec![0; size];
    env::read_slice(&mut body);

    let digest = colorroot_lineage::prove_reachable(&body, |data| {
        Impl::hash_bytes(data).as_bytes().try_into().unwrap()
    })
    .expect("invalid ColorRoot ancestry");
    env::commit_slice(&digest);
}
