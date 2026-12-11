#![cfg_attr(target_os = "zkvm", no_std)]
#![cfg_attr(target_os = "zkvm", no_main)]

#[allow(dead_code)]
#[path = "reveal.rs"]
mod original;

#[path = "batch_reveal.rs"]
mod reveal;

#[cfg(target_os = "zkvm")]
risc0_zkvm::guest::entry!(guest_main);

#[cfg(target_os = "zkvm")]
fn guest_main() {
    use risc0_zkvm::guest::env;
    let mut request = [0; reveal::REQUEST];
    env::read_slice(&mut request);
    let statement = reveal::check(&request).expect("invalid Flop opening");
    env::commit_slice(&statement);
}

#[cfg(not(target_os = "zkvm"))]
mod host;

#[cfg(not(target_os = "zkvm"))]
fn main() -> Result<(), Box<dyn std::error::Error>> {
    host::run()
}
