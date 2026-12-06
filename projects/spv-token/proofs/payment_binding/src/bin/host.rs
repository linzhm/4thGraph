use std::error::Error;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::time::Instant;

use bincode::Options;
use demo70_payment_binding::dual::continuation::{BurnSuccessor, Continuation, ContinuationJournal};
use demo70_payment_binding::dual::{DualClaim, DualJournal, DualPolicy, DualStep};
use demo70_payment_binding::lineage::{Journal, Lineage, Policy, Step};
use demo70_payment_binding::{bind, Claim, Outpoint, Parameters};
use hex::FromHex;
use risc0_binfmt::{compute_image_id, ProgramBinary};
use risc0_zkos_v1compat::V1COMPAT_ELF;
use risc0_zkvm::{default_executor, default_prover, sha::Digest, ExecutorEnv, ProverOpts, Receipt};
use serde_json::json;

#[derive(serde::Deserialize)]
struct ReceivedCoin {
    policy_sha256: [u8; 32],
    outpoint: Outpoint,
    owner: Vec<u8>,
    units: u8,
    frozen: bool,
}

fn codec() -> impl Options {
    bincode::DefaultOptions::new()
        .with_fixint_encoding()
        .reject_trailing_bytes()
        .with_limit(32 * 1024 * 1024)
}

fn verify(image: Digest, expected: &Claim, receipt: &Receipt) -> Result<(), Box<dyn Error>> {
    receipt.verify(image)?;
    if receipt.journal.decode::<Claim>()? != *expected {
        return Err("receipt does not bind the locally expected payment statement".into());
    }
    Ok(())
}

fn run(args: &[String]) -> Result<(), Box<dyn Error>> {
    match args {
        [mode, image, expected, packet] if mode == "verify" => {
            let image = Digest::from_hex(image)?;
            let expected: Claim = serde_json::from_slice(&fs::read(expected)?)?;
            let receipt: Receipt = codec().deserialize(&fs::read(packet)?)?;
            verify(image, &expected, &receipt)?;
            println!("{}", json!({"scope": "payment-wire-and-forkid-binding", "verified": true}));
        }
        [mode, raw, parameters, expected] if mode == "host-check" => {
            let parameters: Parameters = serde_json::from_slice(&fs::read(parameters)?)?;
            let expected: Claim = serde_json::from_slice(&fs::read(expected)?)?;
            if bind(&fs::read(raw)?, &parameters)? != expected {
                return Err("wire hash or ForkID digest differs from the independent BSV fixture".into());
            }
            println!("{}", json!({"host_validation": "verified"}));
        }
        [mode, elf, raw, parameters, expected, out] if mode == "prove" => {
            prove(elf, raw, parameters, expected, out)?;
        }
        [mode, elf, raw, parameters, expected] if mode == "execute" => {
            execute(elf, raw, parameters, expected)?;
        }
        [mode, elf, policy, wire, prior, expected, out] if mode == "issue-lineage" || mode == "renew-lineage" => {
            prove_lineage(mode, elf, policy, wire, prior, expected, out)?;
        }
        [mode, image, expected, packet] if mode == "verify-lineage" => {
            let image = Digest::from_hex(image)?;
            let expected = serde_json::from_slice(&fs::read(expected)?)?;
            let receipt = codec().deserialize(&fs::read(packet)?)?;
            verify_lineage(image, &expected, &receipt)?;
            println!("{}", json!({"scope": "consensus-anchored-demo70-lineage", "verified": true}));
        }
        [mode, image, expected, packet] if mode == "verify-received-lineage" => {
            verify_received_lineage(image, expected, packet)?;
        }
        [mode, elf, policy, side, right, mint, split, payment, expected, out] if mode == "prove-dual-branch" => {
            let wire = [right, mint, split, payment].map(fs::read);
            let [right, mint, split, payment] = wire;
            let wire = [right?, mint?, split?, payment?];
            let mut lengths = [0; 4];
            for (length, part) in lengths.iter_mut().zip(&wire) {
                *length = u32::try_from(part.len())?;
            }
            let step = DualStep::Branch { right: side.parse()?, lengths };
            prove_dual(elf, policy, expected, out, &wire, |_id, _builder| Ok(step))?;
        }
        [mode, elf, policy, left, right, wire, expected, out] if mode == "prove-dual-merge" => {
            let wire = [fs::read(wire)?];
            let length = u32::try_from(wire[0].len())?;
            prove_dual(elf, policy, expected, out, &wire, |image, builder| {
                let left = dual_parent(left, image, builder)?;
                let right = dual_parent(right, image, builder)?;
                Ok(DualStep::Merge { parents: [left, right], length })
            })?;
        }
        [mode, image, expected, packet] if mode == "verify-dual-coin" => {
            let image = Digest::from_hex(image)?;
            let expected: ReceivedCoin = serde_json::from_slice(&fs::read(expected)?)?;
            let receipt: Receipt = codec().deserialize(&fs::read(packet)?)?;
            receipt.verify(image)?;
            let journal: DualJournal = receipt.journal.decode()?;
            if journal.image_id != <[u8; 32]>::from(image) || journal.claim.policy_sha256 != expected.policy_sha256 {
                return Err("dual receipt differs from the locally approved image or policy".into());
            }
            let coin = journal.claim.outputs.iter().find(|coin| coin.outpoint == expected.outpoint
                && coin.owner == expected.owner && coin.units == expected.units && coin.frozen == expected.frozen)
                .ok_or("dual receipt does not authenticate the selected token output and state")?;
            println!("{}", json!({"verified": true, "coin": coin, "right_mask": journal.claim.right_mask,
                "token_inputs": journal.claim.token_inputs, "scope": "consensus-anchored-demo70-dual-lineage"}));
        }
        [mode, elf, policy, merge_image, merge, onward, partial, terminal, expected, output]
            if mode == "prove-burn-lineage" =>
        {
            let wire = [fs::read(onward)?, fs::read(partial)?, fs::read(terminal)?];
            prove_burn(
                elf,
                policy,
                Digest::from_hex(merge_image)?,
                merge,
                &wire,
                expected,
                output,
            )?;
        }
        [mode, image, merge_image, expected, packet] if mode == "verify-burn-lineage" => {
            let image = Digest::from_hex(image)?;
            let merge_image = Digest::from_hex(merge_image)?;
            let expected: Continuation = serde_json::from_slice(&fs::read(expected)?)?;
            let receipt: Receipt = codec().deserialize(&fs::read(packet)?)?;
            let claim = verify_burn(image, merge_image, &expected, &receipt)?;
            println!(
                "{}",
                json!({"verified": true, "scope": "consensus-anchored-demo70-burn-lineage", "claim": claim})
            );
        }
        [mode, image, merge_image, expected, packet] if mode == "verify-continuing-coin" => {
            let image = Digest::from_hex(image)?;
            let merge_image = Digest::from_hex(merge_image)?;
            let expected: ReceivedCoin = serde_json::from_slice(&fs::read(expected)?)?;
            let receipt: Receipt = codec().deserialize(&fs::read(packet)?)?;
            let claim = read_burn(image, merge_image, &receipt)?;
            if claim.policy_sha256 != expected.policy_sha256 {
                return Err("burn receipt differs from the locally approved policy".into());
            }
            let BurnSuccessor::Token(ref survivor) = claim.partial.successor else {
                return Err("burn receipt lacks a partial token successor".into());
            };
            let coin = claim
                .onward
                .iter()
                .chain(std::iter::once(survivor))
                .find(|coin| {
                    coin.outpoint == expected.outpoint
                        && coin.owner == expected.owner
                        && coin.units == expected.units
                        && coin.frozen == expected.frozen
                })
                .ok_or("burn receipt does not authenticate the selected token output and state")?;
            println!(
                "{}",
                json!({"verified": true, "coin": coin, "scope": "consensus-anchored-demo70-burn-lineage"})
            );
        }
        _ => {
            return Err(
                "expected a payment-binding verification or proving command; see the proof README"
                    .into(),
            )
        }
    }
    Ok(())
}

fn prepare(
    elf: &str,
    raw: &str,
    parameters: &str,
    expected: &str,
) -> Result<(Vec<u8>, ExecutorEnv<'static>, Claim, usize), Box<dyn Error>> {
    let raw = fs::read(raw)?;
    let parameters: Parameters = serde_json::from_slice(&fs::read(parameters)?)?;
    let expected: Claim = serde_json::from_slice(&fs::read(expected)?)?;
    let program = ProgramBinary::new(&fs::read(elf)?, V1COMPAT_ELF).encode();
    let mut builder = ExecutorEnv::builder();
    builder
        .write(&parameters)?
        .write(&u32::try_from(raw.len())?)?
        .write_slice(&raw);
    Ok((program, builder.build()?, expected, raw.len()))
}

fn execute(elf: &str, raw: &str, parameters: &str, expected: &str) -> Result<(), Box<dyn Error>> {
    let (program, env, expected, wire_bytes) = prepare(elf, raw, parameters, expected)?;
    let id = compute_image_id(&program)?;
    let start = Instant::now();
    let info = default_executor().execute(env, &program)?;
    if info.journal.decode::<Claim>()? != expected {
        return Err(
            "guest execution does not bind the independently computed payment statement".into(),
        );
    }
    println!(
        "{}",
        json!({"scope": "payment-wire-and-forkid-binding", "proof_generated": false,
        "guest_image_id": id.to_string(), "wire_bytes": wire_bytes, "segments": info.segments.len(),
        "execute_seconds": start.elapsed().as_secs_f64(),
        "user_cycles": info.cycles(), "segment_log2": info.segments.iter().map(|item| item.po2).collect::<Vec<_>>()})
    );
    Ok(())
}

fn prove(
    elf: &str,
    raw: &str,
    parameters: &str,
    expected: &str,
    out: &str,
) -> Result<(), Box<dyn Error>> {
    let (program, env, expected, wire_bytes) = prepare(elf, raw, parameters, expected)?;
    let id = compute_image_id(&program)?;
    let start = Instant::now();
    let info = default_prover().prove_with_opts(env, &program, &ProverOpts::succinct())?;
    let elapsed = start.elapsed().as_secs_f64();
    verify(id, &expected, &info.receipt)?;
    let receipt = codec().serialize(&info.receipt)?;
    OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(out)?
        .write_all(&receipt)?;
    println!(
        "{}",
        json!({"scope": "payment-wire-and-forkid-binding", "proof_generated": true,
        "guest_image_id": id.to_string(), "wire_bytes": wire_bytes, "receipt_bytes": receipt.len(),
        "user_cycles": info.stats.user_cycles, "segments": info.stats.segments, "prove_seconds": elapsed})
    );
    Ok(())
}

fn verify_lineage(
    image: Digest,
    expected: &Lineage,
    receipt: &Receipt,
) -> Result<(), Box<dyn Error>> {
    receipt.verify(image)?;
    let published: Journal = receipt.journal.decode()?;
    if published.image_id != <[u8; 32]>::from(image) || published.lineage != *expected {
        return Err("receipt does not prove the locally expected lineage statement".into());
    }
    Ok(())
}

fn verify_received_lineage(
    image: &str,
    expected: &str,
    packet: &str,
) -> Result<(), Box<dyn Error>> {
    let image = Digest::from_hex(image)?;
    let expected: ReceivedCoin = serde_json::from_slice(&fs::read(expected)?)?;
    let receipt: Receipt = codec().deserialize(&fs::read(packet)?)?;
    receipt.verify(image)?;
    let journal: Journal = receipt.journal.decode()?;
    let coin = &journal.lineage.coin;
    if journal.image_id != <[u8; 32]>::from(image)
        || journal.lineage.policy_sha256 != expected.policy_sha256
        || coin.outpoint != expected.outpoint
        || coin.owner != expected.owner
        || coin.units != expected.units
        || coin.frozen != expected.frozen
    {
        return Err(
            "receipt does not prove the locally expected token output under the approved policy"
                .into(),
        );
    }
    println!(
        "{}",
        json!({"scope": "consensus-anchored-demo70-lineage", "verified": true,
        "coin": coin, "transfer_count": journal.lineage.transfer_count})
    );
    Ok(())
}

fn prove_lineage(
    mode: &str,
    elf: &str,
    policy: &str,
    wire: &str,
    prior: &str,
    expected: &str,
    out: &str,
) -> Result<(), Box<dyn Error>> {
    let policy: Policy = serde_json::from_slice(&fs::read(policy)?)?;
    let expected: Lineage = serde_json::from_slice(&fs::read(expected)?)?;
    let program = ProgramBinary::new(&fs::read(elf)?, V1COMPAT_ELF).encode();
    let id = compute_image_id(&program)?;
    let wire = fs::read(wire)?;
    let mut builder = ExecutorEnv::builder();
    let (step, right) = if mode == "issue-lineage" {
        (Step::Issue, fs::read(prior)?)
    } else {
        let assumption: Receipt = codec().deserialize(&fs::read(prior)?)?;
        assumption.verify(id)?;
        let predecessor: Journal = assumption.journal.decode()?;
        if predecessor.image_id != <[u8; 32]>::from(id) {
            return Err("predecessor journal uses a different approved image".into());
        }
        builder.add_assumption(assumption);
        (
            Step::Transition {
                vout: expected.coin.outpoint.vout,
                predecessor,
            },
            Vec::new(),
        )
    };
    builder
        .write(&(
            <[u8; 32]>::from(id),
            policy,
            step,
            u32::try_from(wire.len())?,
            u32::try_from(right.len())?,
        ))?
        .write_slice(&wire)
        .write_slice(&right);
    let start = Instant::now();
    let info =
        default_prover().prove_with_opts(builder.build()?, &program, &ProverOpts::succinct())?;
    let duration = start.elapsed().as_secs_f64();
    verify_lineage(id, &expected, &info.receipt)?;
    let receipt = codec().serialize(&info.receipt)?;
    OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(out)?
        .write_all(&receipt)?;
    println!(
        "{}",
        json!({"scope": "consensus-anchored-demo70-lineage", "verified": true,
        "guest_image_id": id.to_string(), "receipt_bytes": receipt.len(), "transfer_count": expected.transfer_count,
        "user_cycles": info.stats.user_cycles, "segments": info.stats.segments, "prove_seconds": duration})
    );
    Ok(())
}

fn main() {
    if let Err(error) = run(&std::env::args().skip(1).collect::<Vec<_>>()) {
        eprintln!("payment-binding: {error}");
        std::process::exit(1);
    }
}

fn dual_parent(
    path: &str,
    id: Digest,
    builder: &mut risc0_zkvm::ExecutorEnvBuilder<'_>,
) -> Result<DualJournal, Box<dyn Error>> {
    let receipt: Receipt = codec().deserialize(&fs::read(path)?)?;
    receipt.verify(id)?;
    let journal: DualJournal = receipt.journal.decode()?;
    builder.add_assumption(receipt);
    Ok(journal)
}

fn prove_dual(
    elf: &str,
    policy: &str,
    expected: &str,
    out: &str,
    wire: &[Vec<u8>],
    step: impl FnOnce(
        Digest,
        &mut risc0_zkvm::ExecutorEnvBuilder<'_>,
    ) -> Result<DualStep, Box<dyn Error>>,
) -> Result<(), Box<dyn Error>> {
    let policy: DualPolicy = serde_json::from_slice(&fs::read(policy)?)?;
    let expected: DualClaim = serde_json::from_slice(&fs::read(expected)?)?;
    let program = ProgramBinary::new(&fs::read(elf)?, V1COMPAT_ELF).encode();
    let image = compute_image_id(&program)?;
    let mut builder = ExecutorEnv::builder();
    let step = step(image, &mut builder)?;
    builder.write(&(<[u8; 32]>::from(image), policy, step))?;
    for part in wire {
        builder.write_slice(part);
    }
    let start = Instant::now();
    let info =
        default_prover().prove_with_opts(builder.build()?, &program, &ProverOpts::succinct())?;
    let duration = start.elapsed().as_secs_f64();
    info.receipt.verify(image)?;
    let journal: DualJournal = info.receipt.journal.decode()?;
    if journal.image_id != <[u8; 32]>::from(image) || journal.claim != expected {
        return Err("dual proof journal differs from the independently expected claim".into());
    }
    let receipt = codec().serialize(&info.receipt)?;
    OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(out)?
        .write_all(&receipt)?;
    println!(
        "{}",
        json!({"scope": "consensus-anchored-demo70-dual-lineage", "verified": true,
        "guest_image_id": image.to_string(), "receipt_bytes": receipt.len(), "right_mask": expected.right_mask,
        "user_cycles": info.stats.user_cycles, "segments": info.stats.segments, "prove_seconds": duration})
    );
    Ok(())
}

fn verify_burn(
    image: Digest,
    merge_image: Digest,
    expected: &Continuation,
    receipt: &Receipt,
) -> Result<Continuation, Box<dyn Error>> {
    let claim = read_burn(image, merge_image, receipt)?;
    if claim != *expected {
        return Err("burn receipt differs from the expected continuation".into());
    }
    Ok(claim)
}

fn read_burn(
    image: Digest,
    merge_image: Digest,
    receipt: &Receipt,
) -> Result<Continuation, Box<dyn Error>> {
    receipt.verify(image)?;
    let journal: ContinuationJournal = receipt.journal.decode()?;
    if journal.image_id != <[u8; 32]>::from(image)
        || journal.merge_image_id != <[u8; 32]>::from(merge_image)
    {
        return Err(
            "burn receipt differs from the locally approved continuation or merge image".into(),
        );
    }
    Ok(journal.claim)
}

fn prove_burn(
    elf: &str,
    policy: &str,
    merge_image: Digest,
    merge: &str,
    wires: &[Vec<u8>; 3],
    expected: &str,
    output: &str,
) -> Result<(), Box<dyn Error>> {
    let policy: DualPolicy = serde_json::from_slice(&fs::read(policy)?)?;
    let expected: Continuation = serde_json::from_slice(&fs::read(expected)?)?;
    let program = ProgramBinary::new(&fs::read(elf)?, V1COMPAT_ELF).encode();
    let image = compute_image_id(&program)?;
    let mut lengths = [0; 3];
    for (length, wire) in lengths.iter_mut().zip(wires) {
        *length = u32::try_from(wire.len())?;
    }
    let mut builder = ExecutorEnv::builder();
    let predecessor = dual_parent(merge, merge_image, &mut builder)?;
    builder.write(&(
        <[u8; 32]>::from(image),
        <[u8; 32]>::from(merge_image),
        policy,
        predecessor,
        lengths,
    ))?;
    for wire in wires {
        builder.write_slice(wire);
    }
    let start = Instant::now();
    let info =
        default_prover().prove_with_opts(builder.build()?, &program, &ProverOpts::succinct())?;
    let duration = start.elapsed().as_secs_f64();
    verify_burn(image, merge_image, &expected, &info.receipt)?;
    let receipt = codec().serialize(&info.receipt)?;
    OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(output)?
        .write_all(&receipt)?;
    println!(
        "{}",
        json!({"scope": "consensus-anchored-demo70-burn-lineage", "verified": true,
        "guest_image_id": image.to_string(), "merge_image_id": merge_image.to_string(), "receipt_bytes": receipt.len(),
        "user_cycles": info.stats.user_cycles, "segments": info.stats.segments, "prove_seconds": duration})
    );
    Ok(())
}
