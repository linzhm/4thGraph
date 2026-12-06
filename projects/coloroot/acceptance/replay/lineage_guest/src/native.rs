use sha2::{Digest, Sha256};
use std::{env, fs};

fn run() -> Result<(), Box<dyn std::error::Error>> {
    let paths: Vec<_> = env::args_os().skip(1).collect();
    let [input, output] = paths.as_slice() else {
        return Err("expected input and journal paths".into());
    };
    let witness = fs::read(input)?;
    let journal = colorroot_lineage::prove_frame(&witness, |bytes| Sha256::digest(bytes).into())?;
    fs::write(output, journal)?;
    Ok(())
}

fn main() -> std::process::ExitCode {
    if let Err(error) = run() {
        eprintln!("{error}");
        return std::process::ExitCode::FAILURE;
    }
    std::process::ExitCode::SUCCESS
}
