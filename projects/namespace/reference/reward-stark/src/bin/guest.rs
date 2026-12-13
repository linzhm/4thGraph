#![no_main]
use namespace_reward_stark::{check, LIMIT};
use risc0_zkvm::{
    guest::env,
    sha::{Impl as Sha, Sha256},
};
risc0_zkvm::guest::entry!(main);

fn main() {
    let mut size = [0; 4];
    env::read_slice(&mut size);
    let n = u32::from_le_bytes(size) as usize;
    assert!(n <= 16 + 62 * LIMIT);
    let mut raw = vec![0u8; n];
    env::read_slice(&mut raw);
    let end = check(&raw);
    env::commit_slice(&raw[..16]);
    env::commit_slice(Sha::hash_bytes(&raw[16..end]).as_bytes());
    env::commit_slice(Sha::hash_bytes(&raw[end..]).as_bytes());
}
