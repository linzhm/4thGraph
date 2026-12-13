use std::io::Write;
use std::path::{Path, PathBuf};
use std::time::Instant;
use std::{env, fs};

use anyhow::{anyhow, bail, ensure, Context, Result};
use bincode::Options;
use risc0_zkvm::sha::{Digest, Digestible};
use risc0_zkvm::{
    compute_image_id, Executor, ExecutorEnv, ExitCode, ExternalProver, InnerReceipt, Prover,
    ProverOpts, Receipt, ReceiptClaim,
};
use serde::Deserialize;
use serde_json::json;
use tempfile::NamedTempFile;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ParentFile {
    receipt: PathBuf,
    image_id: String,
    journal: String,
}

struct Parent {
    receipt: Receipt,
    image_id: Digest,
    journal: [u8; 32],
    receipt_bytes: usize,
}

fn parse_bytes(value: &str) -> Result<[u8; 32]> {
    let mut bytes = [0; 32];
    hex::decode_to_slice(value, &mut bytes).context("expected exactly 32 hex-encoded bytes")?;
    Ok(bytes)
}

fn read(path: &Path) -> Result<Vec<u8>> {
    fs::read(path).with_context(|| format!("reading {}", path.display()))
}

fn receipt_encoding() -> impl Options {
    bincode::DefaultOptions::new()
        .with_fixint_encoding()
        .reject_trailing_bytes()
}

fn verify_receipt(receipt: &Receipt, image_id: Digest, journal: &[u8; 32]) -> Result<()> {
    ensure!(
        matches!(receipt.inner, InnerReceipt::Succinct(_)),
        "expected a native succinct RISC Zero receipt"
    );
    ensure!(
        receipt.journal.bytes.as_slice() == journal,
        "receipt journal differs from the expected journal"
    );
    receipt.verify(image_id)?;
    Ok(())
}

fn load_parents(manifest: &Path) -> Result<Vec<Parent>> {
    let files: Vec<ParentFile> = serde_json::from_slice(&read(manifest)?)
        .with_context(|| format!("parsing {}", manifest.display()))?;
    ensure!(
        (1..=2).contains(&files.len()),
        "expected one or two parents"
    );
    let directory = manifest.parent().unwrap_or_else(|| Path::new("."));
    let mut parents: Vec<Parent> = Vec::with_capacity(files.len());
    for file in files {
        let image_id = Digest::from_bytes(parse_bytes(&file.image_id)?);
        let journal = parse_bytes(&file.journal)?;
        ensure!(
            parents
                .iter()
                .all(|parent| (parent.image_id, parent.journal) != (image_id, journal)),
            "duplicate parent claim"
        );
        let path = directory.join(&file.receipt);
        let raw = read(&path)?;
        let receipt: Receipt = receipt_encoding()
            .with_limit(raw.len() as u64)
            .deserialize(&raw)
            .with_context(|| format!("decoding parent receipt {}", path.display()))?;
        verify_receipt(&receipt, image_id, &journal)
            .with_context(|| format!("checking parent receipt {}", path.display()))?;
        parents.push(Parent {
            receipt,
            image_id,
            journal,
            receipt_bytes: raw.len(),
        });
    }
    Ok(parents)
}

fn executor_env(
    witness: &[u8],
    parents: &[Parent],
    segment_po2: Option<u32>,
) -> Result<ExecutorEnv<'static>> {
    let mut builder = ExecutorEnv::builder();
    builder.write_slice(witness);
    if let Some(limit) = segment_po2 {
        builder.segment_limit_po2(limit);
    }
    for parent in parents {
        builder.add_assumption(parent.receipt.clone());
    }
    builder.build()
}

fn write_new_receipt(destination: &Path, raw: &[u8]) -> Result<()> {
    let directory = destination
        .parent()
        .filter(|parent| !parent.as_os_str().is_empty())
        .unwrap_or_else(|| Path::new("."));
    let mut temporary = NamedTempFile::new_in(directory)?;
    temporary.write_all(raw)?;
    temporary.as_file().sync_all()?;
    temporary
        .persist_noclobber(destination)
        .with_context(|| format!("publishing {}", destination.display()))?;
    Ok(())
}

fn main() -> Result<()> {
    ensure!(
        env::var_os("RISC0_DEV_MODE").is_none(),
        "unset RISC0_DEV_MODE"
    );
    let args: Vec<String> = env::args().skip(1).collect();
    let [mode, r0vm, image, witness, journal, approved_image, destination, manifest] =
        args.as_slice()
    else {
        bail!("usage: colorroot-renewal-host execute|prove R0VM IMAGE_FILE WITNESS_FILE JOURNAL_FILE APPROVED_RENEWAL_IMAGE_ID OUTPUT_RECEIPT PARENT_ASSUMPTIONS_JSON");
    };
    let destination = match mode.as_str() {
        "execute" if destination == "-" => None,
        "execute" => bail!("execute requires '-' for OUTPUT_RECEIPT"),
        "prove" if destination == "-" => bail!("prove requires an output receipt path"),
        "prove" => {
            let path = Path::new(destination);
            ensure!(!path.exists(), "output receipt already exists");
            Some(path)
        }
        _ => bail!("expected execute or prove"),
    };

    let r0vm = fs::canonicalize(r0vm).context("resolving the local r0vm executable")?;
    ensure!(r0vm.is_file(), "r0vm must be a local executable file");
    let prover = ExternalProver::new("colorroot-renewal", &r0vm);
    let image = read(Path::new(image))?;
    let image_id = Digest::from_bytes(parse_bytes(approved_image)?);
    ensure!(
        compute_image_id(&image)? == image_id,
        "renewal image differs from the approved image ID"
    );
    let witness = read(Path::new(witness))?;
    let journal: [u8; 32] = read(Path::new(journal))?
        .try_into()
        .map_err(|_| anyhow!("expected exactly 32 raw journal bytes"))?;
    let parents = load_parents(Path::new(manifest))?;
    let segment_po2 = env::var("COLORROOT_SEGMENT_PO2")
        .ok()
        .map(|value| {
            value
                .parse::<u32>()
                .context("invalid COLORROOT_SEGMENT_PO2")
        })
        .transpose()?;

    let started = Instant::now();
    let session = prover.execute(executor_env(&witness, &parents, segment_po2)?, &image)?;
    let execute_seconds = started.elapsed().as_secs_f64();
    ensure!(
        session.exit_code == ExitCode::Halted(0) && session.journal.bytes.as_slice() == journal,
        "guest execution did not commit the expected renewal journal"
    );
    let claim = session
        .receipt_claim
        .as_ref()
        .context("executor omitted the receipt claim")?;
    // The session claim omits assumptions backed by receipts. Its output must be unconditional.
    let expected = ReceiptClaim::ok(image_id, journal.to_vec());
    ensure!(
        claim.output.digest() == expected.output.digest(),
        "guest execution has an unexpected output claim or unresolved assumption"
    );

    let segment_sizes: Vec<_> = session.segments.iter().map(|segment| segment.po2).collect();
    let padded_cycles = segment_sizes.iter().map(|size| 1u64 << size).sum::<u64>();
    let mut report = json!({
        "status": "executed",
        "image_id": hex::encode(image_id.as_bytes()),
        "journal": hex::encode(journal),
        "provided_parent_receipts": parents.len(),
        "parent_receipt_bytes": parents.iter().map(|parent| parent.receipt_bytes).collect::<Vec<_>>(),
        "segment_limit_po2": segment_po2,
        "segments": session.segments.len(),
        "segment_sizes_po2": segment_sizes,
        "padded_cycles": padded_cycles,
        "user_cycles": session.cycles(),
        "execute_seconds": execute_seconds,
    });
    if let Some(destination) = destination {
        let started = Instant::now();
        let result = prover.prove_with_opts(
            executor_env(&witness, &parents, segment_po2)?,
            &image,
            &ProverOpts::succinct(),
        )?;
        let prove_seconds = started.elapsed().as_secs_f64();
        verify_receipt(&result.receipt, image_id, &journal)
            .context("checking successor receipt")?;
        let raw = receipt_encoding().serialize(&result.receipt)?;
        write_new_receipt(destination, &raw)?;
        report["status"] = json!("proved_and_verified");
        report["successor_receipt_bytes"] = json!(raw.len());
        report["prove_seconds"] = json!(prove_seconds);
    }
    println!("{report}");
    Ok(())
}
