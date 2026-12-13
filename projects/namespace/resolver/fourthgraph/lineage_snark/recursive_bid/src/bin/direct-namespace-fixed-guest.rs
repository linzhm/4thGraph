#![no_main]

use risc0_zkvm::guest::env;
use std::io::{BufReader, Read};
use yns_recursive_bid::direct_namespace_fixed_delivery::{
    transition, State, JOURNAL_BYTES, MAX_SOURCE_WITNESS,
};

risc0_zkvm::guest::entry!(main);

fn main() {
    let mut mode = [0u8];
    env::read_slice(&mut mode);
    let (image, previous) = match mode {
        [0] => {
            let mut image = [0; 32];
            env::read_slice(&mut image);
            (image, None)
        }
        [1] => {
            let mut journal = [0; JOURNAL_BYTES];
            env::read_slice(&mut journal);
            let prior = State::from_journal(&journal).expect("invalid fixed delivery checkpoint");
            env::verify(prior.image(), &journal).expect("invalid fixed delivery prior receipt");
            (prior.image(), Some(prior))
        }
        _ => panic!("unsupported fixed delivery proof mode"),
    };
    let mut length = [0; 4];
    env::read_slice(&mut length);
    let length = u32::from_le_bytes(length);
    assert!(length as usize <= MAX_SOURCE_WITNESS);
    let mut input = BufReader::new(env::stdin()).take(u64::from(length));
    let state = transition(image, &mut input, previous).expect("invalid fixed delivery provenance");
    assert_eq!(input.limit(), 0, "fixed delivery witness frame ended prematurely");
    env::commit_slice(&state.journal());
}
