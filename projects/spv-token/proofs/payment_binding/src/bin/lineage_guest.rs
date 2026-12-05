#![no_main]
#![no_std]

extern crate alloc;

use alloc::{vec, vec::Vec};
use demo70_payment_binding::{
    lineage::{issue, transfer, Journal, Policy, Step},
    MAX_WIRE_BYTES,
};
use risc0_zkvm::guest::env;

risc0_zkvm::guest::entry!(main);

fn read_wire(length: u32) -> Vec<u8> {
    let length = length as usize;
    assert!(length <= MAX_WIRE_BYTES);
    let mut raw = vec![0u8; length];
    env::read_slice(&mut raw);
    raw
}

fn main() {
    let (image_id, policy, step, current_len, right_len): ([u8; 32], Policy, Step, u32, u32) =
        env::read();
    let current = read_wire(current_len);
    let lineage = match step {
        Step::Issue => issue(&policy, &read_wire(right_len), &current),
        Step::Transfer { vout, predecessor } => {
            assert_eq!(predecessor.image_id, image_id);
            let journal = risc0_zkvm::serde::to_vec(&predecessor).unwrap();
            env::verify(image_id, &journal).unwrap();
            transfer(&policy, &predecessor.lineage, &current, vout)
        }
    }
    .expect("managed Demo-70 lineage relation");
    env::commit(&Journal { image_id, lineage });
}
