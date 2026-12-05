#![no_main]
#![no_std]

extern crate alloc;

use alloc::vec;
use demo70_payment_binding::{bind, Parameters, MAX_WIRE_BYTES};
use risc0_zkvm::guest::env;

risc0_zkvm::guest::entry!(main);

fn main() {
    let parameters: Parameters = env::read();
    let length = env::read::<u32>() as usize;
    assert!(length <= MAX_WIRE_BYTES);
    let mut raw = vec![0u8; length];
    env::read_slice(&mut raw);
    let claim = bind(&raw, &parameters).expect("expected a canonical managed Demo-70 payment");
    env::commit(&claim);
}
