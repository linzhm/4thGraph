#![no_main]
#![no_std]

extern crate alloc;

use alloc::{vec, vec::Vec};
use demo70_payment_binding::dual::{
    continuation::{continue_merge, ContinuationJournal},
    DualJournal, DualPolicy, MAX_DUAL_WIRE_BYTES,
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
    let (image_id, merge_image_id, policy, parent, lengths): (
        [u8; 32],
        [u8; 32],
        DualPolicy,
        DualJournal,
        [u32; 3],
    ) = env::read();
    assert_eq!(parent.image_id, merge_image_id);
    let journal = risc0_zkvm::serde::to_vec(&parent).unwrap();
    env::verify(merge_image_id, &journal).unwrap();
    let wires = lengths.map(read_wire);
    let claim = continue_merge(
        &policy,
        &parent,
        wires.each_ref().map(|part| part.as_slice()),
    )
    .expect("active Demo-70 continuation and burn relation");
    env::commit(&ContinuationJournal {
        image_id,
        merge_image_id,
        claim,
    });
}
