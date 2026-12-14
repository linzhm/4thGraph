//! Execute one complete gated OPEN + BID history locally. No receipt is produced.
#[cfg(not(feature = "gated-v8"))]
fn main() {
    panic!("requires --features gated-v8");
}

#[cfg(feature = "gated-v8")]
fn main() -> Result<(), Box<dyn std::error::Error>> {
    use risc0_binfmt::ProgramBinary;
    use risc0_zkos_v1compat::V1COMPAT_ELF;
    use risc0_zkvm::{Executor, ExecutorEnv, ExitCode, ExternalProver};
    use std::{env, fs, path::PathBuf};
    use yns_recursive_bid::direct_namespace_fixed_delivery::MAX_SOURCE_WITNESS;

    let args = env::args_os()
        .skip(1)
        .map(PathBuf::from)
        .collect::<Vec<_>>();
    let [tools, graph] = args.as_slice() else {
        return Err("expected gated tool and exported graph directories".into());
    };
    let elf = fs::read(tools.join("direct-namespace-fixed-guest"))?;
    let program = ProgramBinary::new(&elf, V1COMPAT_ELF);
    let image = program.compute_image_id()?;
    assert_eq!(image.as_bytes(), fs::read(graph.join("binding"))?);
    let file = graph.join("history");
    assert!(fs::metadata(&file)?.len() <= MAX_SOURCE_WITNESS as u64);
    let history = fs::read(file)?;
    let environment = ExecutorEnv::builder()
        .session_limit(Some(1 << 32))
        .write_slice(&[0u8])
        .write_slice(image.as_bytes())
        .write_slice(&u32::try_from(history.len())?.to_le_bytes())
        .write_slice(&history)
        .build()?;
    let engine = ExternalProver::new("gated-v8", tools.join("r0vm"));
    let run = engine.execute(environment, &program.encode())?;
    assert_eq!(run.exit_code, ExitCode::Halted(0));
    assert_eq!(run.journal.bytes, fs::read(graph.join("frontier.journal"))?);
    println!(
        "execution only: {} bytes, {} segments, {} user cycles",
        history.len(),
        run.segments.len(),
        run.cycles()
    );
    Ok(())
}
