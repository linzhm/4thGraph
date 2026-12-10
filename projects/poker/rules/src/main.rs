use mosaic_poker_rules::{MAX_REPLAY_BYTES, RejectExternalEvidence, SignedReplay, replay};
use std::{
    env,
    fs::File,
    io::{self, Read},
    process::ExitCode,
};

fn run() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = env::args_os().skip(1);
    let path = args
        .next()
        .ok_or("usage: poker-rules-replay SIGNED_HAND.json")?;
    if args.next().is_some() {
        return Err("usage: poker-rules-replay SIGNED_HAND.json".into());
    }
    let mut bytes = Vec::new();
    File::open(path)?
        .take(MAX_REPLAY_BYTES + 1)
        .read_to_end(&mut bytes)?;
    if bytes.len() as u64 > MAX_REPLAY_BYTES {
        return Err("signed replay exceeds byte limit".into());
    }
    let input: SignedReplay = serde_json::from_slice(&bytes)?;
    let result = replay(&input, &RejectExternalEvidence)?;
    serde_json::to_writer_pretty(io::stdout().lock(), &result)?;
    println!();
    Ok(())
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("{error}");
            ExitCode::FAILURE
        }
    }
}
