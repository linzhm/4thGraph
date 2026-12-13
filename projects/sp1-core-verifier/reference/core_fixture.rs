//! Build as a local binary in the pinned upstream sp1-sdk workspace.
use std::{borrow::Borrow, env, fs, path::Path};

use anyhow::{ensure, Context, Result};
use bincode::Options;
use p3_baby_bear::BabyBear;
use p3_challenger::{CanObserve, FieldChallenger};
use p3_field::{AbstractExtensionField, AbstractField, PrimeField32};
use serde_json::{json, Value};
use sp1_core_machine::riscv::RiscvAir;
use sp1_primitives::io::sha256_hash;
use sp1_sdk::{
    HashableKey, Prover, ProverClient, SP1Proof, SP1ProofWithPublicValues, SP1Stdin,
    SP1VerifyingKey, SP1_CIRCUIT_VERSION,
};
use sp1_stark::{
    air::{MachineAir, PublicValues, SP1_PROOF_NUM_PV_ELTS},
    baby_bear_poseidon2::{BabyBearPoseidon2, Challenge, Challenger},
    ShardProof, StarkGenericConfig, Word, PROOF_MAX_NUM_PVS,
};

const ELF: &[u8] = include_bytes!("fourthgraph-fibonacci.elf");
const INPUT: u32 = 10;
const PUBLIC: [u8; 12] = [10, 0, 0, 0, 55, 0, 0, 0, 89, 0, 0, 0];
const ACCEPTANCE_INPUT: u32 = 11;
const ACCEPTANCE_PUBLIC: [u8; 12] = [11, 0, 0, 0, 89, 0, 0, 0, 144, 0, 0, 0];
const MAX_PROOF_BYTES: u64 = 8 << 20;

fn canonical(fields: &[BabyBear]) -> Vec<u32> {
    fields
        .iter()
        .map(|field| field.as_canonical_u32())
        .collect()
}

fn inspect(
    bundle: &SP1ProofWithPublicValues,
    vk: &SP1VerifyingKey,
    expected_public: &[u8; 12],
) -> Result<(Value, Challenger)> {
    ensure!(
        bundle.sp1_version == SP1_CIRCUIT_VERSION,
        "wrong circuit version"
    );
    ensure!(bundle.tee_proof.is_none(), "expected local SDK envelope");
    ensure!(
        bundle.public_values.as_slice() == expected_public,
        "wrong public values"
    );
    let SP1Proof::Core(shards) = &bundle.proof else {
        anyhow::bail!("expected an SP1 Core proof");
    };
    ensure!(shards.len() == 1, "expected one Core shard");
    for shard in shards {
        ensure!(
            shard.public_values.len() == PROOF_MAX_NUM_PVS,
            "wrong shard field count"
        );
    }
    let shard = shards.last().context("missing terminal shard")?;
    let public = &shard.public_values[..SP1_PROOF_NUM_PV_ELTS];
    let terminal: &PublicValues<Word<BabyBear>, BabyBear> = public.borrow();
    ensure!(
        terminal.deferred_proofs_digest == [BabyBear::zero(); 8],
        "nonzero deferred proofs digest"
    );
    ensure!(
        terminal.next_pc == BabyBear::zero() && terminal.exit_code == BabyBear::zero(),
        "terminal shard should exit successfully"
    );
    let digest_bytes = canonical(&public[..32])
        .into_iter()
        .map(u8::try_from)
        .collect::<Result<Vec<_>, _>>()?;
    ensure!(
        digest_bytes == bundle.public_values.hash(),
        "wrong SHA-256 digest limbs"
    );

    let mut preamble = vk.vk.commit.as_ref().to_vec();
    preamble.push(vk.vk.pc_start);
    preamble.extend(vk.vk.initial_global_cumulative_sum.0.x.0);
    preamble.extend(vk.vk.initial_global_cumulative_sum.0.y.0);
    preamble.push(BabyBear::zero());

    let mut challenger = BabyBearPoseidon2::new().challenger();
    vk.vk.observe_into(&mut challenger);
    challenger.observe_slice(public);
    challenger.observe(shard.commitment.main_commit.clone());
    let challenges: Vec<_> = (0..2)
        .flat_map(|_| {
            let challenge: Challenge = challenger.sample_ext_element();
            canonical(challenge.as_base_slice())
        })
        .collect();
    let main_commit: &[BabyBear; 8] = shard.commitment.main_commit.as_ref();
    let derived = json!({
        "circuit_version": bundle.sp1_version,
        "elf_sha256": hex::encode(sha256_hash(ELF)),
        "public_values_hex": hex::encode(expected_public),
        "program_vk_hash_u32": vk.hash_u32(),
        "vk_preamble": canonical(&preamble),
        "shard_count": shards.len(),
        "main_commitment": canonical(main_commit),
        "shard_public_values": canonical(public),
        "shard_has_cpu": shard.contains_cpu(),
        "lookup_challenge_coefficients": challenges,
    });
    Ok((derived, challenger))
}

fn quotient_transcript(
    shard: &ShardProof<BabyBearPoseidon2>,
    challenger: &mut Challenger,
) -> Result<Value> {
    let permutation_commitment = shard.commitment.permutation_commit.clone();
    challenger.observe(permutation_commitment.clone());

    let machine = RiscvAir::machine(BabyBearPoseidon2::new());
    let chips: Vec<_> = machine.shard_chips_ordered(&shard.chip_ordering).collect();
    ensure!(
        chips.len() == shard.opened_values.chips.len(),
        "chip opening count differs"
    );
    let chip_cumulative_sums: Vec<_> = chips
        .into_iter()
        .zip(&shard.opened_values.chips)
        .map(|(chip, opening)| {
            let local = opening.local_cumulative_sum.as_base_slice();
            let global_x = &opening.global_cumulative_sum.0.x.0;
            let global_y = &opening.global_cumulative_sum.0.y.0;
            challenger.observe_slice(local);
            challenger.observe_slice(global_x);
            challenger.observe_slice(global_y);
            json!({
                "chip": chip.name(),
                "local": canonical(local),
                "global_x": canonical(global_x),
                "global_y": canonical(global_y),
            })
        })
        .collect();
    let alpha: Challenge = challenger.sample_ext_element();
    Ok(json!({
        "permutation_commitment": canonical(permutation_commitment.as_ref()),
        "chip_cumulative_sums": chip_cumulative_sums,
        "alpha_coefficients": canonical(alpha.as_base_slice()),
    }))
}

fn zeta_transcript(
    shard: &ShardProof<BabyBearPoseidon2>,
    challenger: &mut Challenger,
) -> Result<Value> {
    let commitment = shard.commitment.quotient_commit.clone();
    challenger.observe(commitment.clone());
    let zeta: Challenge = challenger.sample_ext_element();

    let machine = RiscvAir::machine(BabyBearPoseidon2::new());
    let pcs_evaluations: usize = machine
        .shard_chips_ordered(&shard.chip_ordering)
        .zip(&shard.opened_values.chips)
        .map(|(chip, opening)| {
            let local = opening.preprocessed.local.len() + opening.main.local.len();
            let next = if chip.local_only() {
                0
            } else {
                opening.preprocessed.next.len() + opening.main.next.len()
            };
            local + next + opening.permutation.local.len() + opening.permutation.next.len()
                + opening.quotient.iter().map(Vec::len).sum::<usize>()
        })
        .sum();
    let opening = &shard.opening_proof;
    Ok(json!({
        "quotient_commitment": canonical(commitment.as_ref()),
        "zeta_coefficients": canonical(zeta.as_base_slice()),
        "opening_footprint": {
            "air_chips": shard.opened_values.chips.len(),
            "pcs_extension_evaluations": pcs_evaluations,
            "pcs_serialized_opening_bytes": bincode::serialized_size(opening)?,
            "fri_commit_phases": opening.fri_proof.commit_phase_commits.len(),
            "fri_queries": opening.fri_proof.query_proofs.len(),
        },
    }))
}

fn decode_receipt(receipt: &[u8]) -> Result<SP1ProofWithPublicValues> {
    Ok(bincode::DefaultOptions::new()
        .with_fixint_encoding()
        .reject_trailing_bytes()
        .with_limit(MAX_PROOF_BYTES)
        .deserialize(receipt)?)
}

fn main() -> Result<()> {
    let args: Vec<_> = env::args_os().skip(1).collect();
    ensure!(
        args.len() == 2,
        "usage: fourthgraph_core_fixture prove|verify|transcript|prove-acceptance|roundtrip|roundtrip-acceptance|zeta|zeta-acceptance RECEIPT"
    );
    ensure!(
        env::var("FRI_QUERIES").is_err(),
        "unset FRI_QUERIES for the upstream default"
    );
    let mode = args[0].to_str().context("invalid mode")?;
    ensure!(
        matches!(
            mode,
            "prove" | "verify" | "transcript" | "prove-acceptance" | "roundtrip" | "roundtrip-acceptance"
                | "zeta" | "zeta-acceptance"
        ),
        "invalid mode"
    );
    let path = Path::new(&args[1]);
    let acceptance = mode == "prove-acceptance";
    let roundtrip = matches!(mode, "roundtrip" | "roundtrip-acceptance");
    let zeta = matches!(mode, "zeta" | "zeta-acceptance");
    if acceptance {
        ensure!(
            !path.exists(),
            "use a fresh output path for the acceptance receipt"
        );
    }
    let (input, expected_public) = if acceptance || matches!(mode, "roundtrip-acceptance" | "zeta-acceptance") {
        (ACCEPTANCE_INPUT, &ACCEPTANCE_PUBLIC)
    } else {
        (INPUT, &PUBLIC)
    };
    let client = ProverClient::builder().cpu().build();
    let (pk, vk) = client.setup(ELF);
    let mut stdin = SP1Stdin::new();
    stdin.write(&input);
    let (executed_public, execution) = client.execute(ELF, &stdin).cycle_limit(8192).run()?;
    ensure!(
        executed_public.as_slice() == expected_public,
        "unexpected guest output: {}",
        hex::encode(executed_public.as_slice())
    );
    if mode == "prove" || acceptance {
        let proof = client
            .prove(&pk, &stdin)
            .core()
            .shard_size(1 << 16)
            .shard_batch_size(1)
            .cycle_limit(8192)
            .run()?;
        inspect(&proof, &vk, expected_public)?;
        client.verify(&proof, &vk)?;
        proof.save(path)?;
    }

    ensure!(
        path.metadata()?.len() <= MAX_PROOF_BYTES,
        "fixture receipt exceeds limit"
    );
    let receipt = fs::read(path)?;
    let bundle = decode_receipt(&receipt)?;
    let (mut derived, mut challenger) = inspect(&bundle, &vk, expected_public)?;
    client.verify(&bundle, &vk)?;
    if mode == "transcript" || acceptance || roundtrip || zeta {
        let SP1Proof::Core(shards) = &bundle.proof else {
            anyhow::bail!("expected an SP1 Core proof");
        };
        derived["quotient_transcript"] = quotient_transcript(&shards[0], &mut challenger)?;
        if zeta {
            derived["zeta_transcript"] = zeta_transcript(&shards[0], &mut challenger)?;
        }
    }
    if roundtrip {
        // The SDK's save() uses this bincode encoding. Maps may serialize in a
        // different order, so compare normalized exports and verify the entire proof again.
        let encoded = bincode::serialize(&bundle)?;
        let decoded = decode_receipt(&encoded)?;
        let (mut reread, mut challenger) = inspect(&decoded, &vk, expected_public)?;
        let SP1Proof::Core(shards) = &decoded.proof else {
            anyhow::bail!("expected an SP1 Core proof");
        };
        reread["quotient_transcript"] = quotient_transcript(&shards[0], &mut challenger)?;
        ensure!(reread == derived, "encoding changed the normalized SDK export");
        client.verify(&decoded, &vk)?;
        derived["encoding_roundtrip"] = json!({
            "receipt_bytes": receipt.len(),
            "reencoded_bytes": encoded.len(),
            "sdk_verified": true,
            "normalized_export_equal": true,
        });
    }
    derived["receipt_sha256"] = json!(hex::encode(sha256_hash(&receipt)));
    derived["guest_instructions"] = json!(execution.total_instruction_count());
    println!("{}", serde_json::to_string_pretty(&derived)?);
    Ok(())
}
