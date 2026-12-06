#![no_main]
#![no_std]

extern crate alloc;

use alloc::{vec, vec::Vec};
use demo70_payment_binding::dual::{
    branch, merge, DualJournal, DualPolicy, DualStep, MAX_DUAL_WIRE_BYTES,
};
use risc0_zkvm::guest::env;

risc0_zkvm::guest::entry!(main);

fn read_wire(length: u32) -> Vec<u8> {
    let length = length as usize;
    assert!(length <= MAX_DUAL_WIRE_BYTES);
    let mut raw = vec![0u8; length];
    env::read_slice(&mut raw);
    raw
}

fn main() {
    let (image_id, policy, step): ([u8; 32], DualPolicy, DualStep) = env::read();
    let claim = match step {
        DualStep::Branch { right, lengths } => {
            let wire = lengths.map(read_wire);
            branch(&policy, right, wire.each_ref().map(|part| part.as_slice()))
        }
        DualStep::Merge { parents, length } => {
            for parent in &parents {
                assert_eq!(parent.image_id, image_id);
                let journal = risc0_zkvm::serde::to_vec(parent).unwrap();
                env::verify(image_id, &journal).unwrap();
            }
            merge(&policy, &parents, &read_wire(length))
        }
    }
    .expect("active Demo-70 dual lineage relation");
    env::commit(&DualJournal { image_id, claim });
}
