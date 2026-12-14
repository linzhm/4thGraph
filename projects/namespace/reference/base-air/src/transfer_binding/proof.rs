//! Transparent, non-hiding host proof for the isolated signed v11 STEP.
//! No external verifier key, AIR selection, prior override or trusted setup.
use super::*;
use p3_challenger::{CanObserve, DuplexChallenger};
use p3_commit::ExtensionMmcs;
use p3_dft::Radix2DitParallel;
use p3_field::{Field as P3Field, extension::BinomialExtensionField};
use p3_fri::{FriParameters, TwoAdicFriPcs};
use p3_goldilocks::{Poseidon2Goldilocks, default_goldilocks_poseidon2_8};
use p3_matrix::dense::RowMajorMatrix;
use p3_merkle_tree::MerkleTreeMmcs;
use p3_symmetric::{PaddingFreeSponge, TruncatedPermutation};
use p3_uni_stark::{
    Proof, StarkConfig, prove_with_preprocessed, setup_preprocessed, verify_with_preprocessed,
};
use std::{fs, io::Write, path::PathBuf, time::Instant};

type Perm = Poseidon2Goldilocks<8>;
type Hash = PaddingFreeSponge<Perm, 8, 4, 4>;
type Compress = TruncatedPermutation<Perm, 2, 4, 8>;
type Packed = <F as P3Field>::Packing;
type Tree = MerkleTreeMmcs<Packed, Packed, Hash, Compress, 2, 4>;
type Ext = BinomialExtensionField<F, 2>;
type Pcs = TwoAdicFriPcs<F, Radix2DitParallel<F>, Tree, ExtensionMmcs<F, Ext, Tree>>;
type Config = StarkConfig<Pcs, Ext, DuplexChallenger<F, Perm, 8, 4>>;
const LOG_ROWS: usize = 11;
const TAG: &[u8] = b"4thGraph/Namespace/v11/TRANSFER/YNSLIN01/host-fri-pair-v2";

fn sha256(data: &[u8]) -> [u8; 32] {
    Sha256.hash_iter(data.iter().copied())
}
fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|x| format!("{x:02x}")).collect()
}
fn identity() -> [u8; 32] {
    // Length-independent framing via fixed-size digests. Fail closed across
    // revisions of the AIR, template, pinned prior or FRI parameters.
    let parts: &[&[u8]] = &[
        TAG,
        include_bytes!("../main.rs"),
        include_bytes!("mod.rs"),
        include_bytes!("../../../fixtures/claim-v11/base.hex.gz"),
        PRIOR,
        include_bytes!("step.rs"),
        include_bytes!("gold.rs"),
        include_bytes!("../sha.rs"),
        include_bytes!("proof.rs"),
        include_bytes!("../../Cargo.lock"),
        include_bytes!("../../../fixtures/claim-v11/transfer.hex.gz"),
    ];
    Sha256.hash_iter(parts.iter().flat_map(|part| sha256(part)))
}
fn config(domain: [u8; 32]) -> Config {
    let perm = default_goldilocks_poseidon2_8();
    let tree = Tree::new(Hash::new(perm.clone()), Compress::new(perm.clone()), 0);
    let params = FriParameters {
        log_blowup: 2,
        log_final_poly_len: 0,
        max_log_arity: 1,
        num_queries: 64,
        commit_proof_of_work_bits: 0,
        query_proof_of_work_bits: 0,
        mmcs: ExtensionMmcs::new(tree.clone()),
    };
    let pcs = Pcs::new(Radix2DitParallel::default(), tree, params);
    let mut challenger = DuplexChallenger::new(perm);
    challenger.observe_slice(&domain.map(F::from_u8));
    Config::new(pcs, challenger)
}
fn path() -> PathBuf {
    std::env::var_os("V11_STEP_PROOF")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("target/v11-step-pair.bin")
        })
}
fn verify_bytes(bytes: &[u8]) {
    let id = identity();
    let cfg = config(id);
    let (_, vk) = setup_preprocessed(&cfg, &Step, LOG_ROWS).unwrap();
    assert_eq!((vk.width, vk.degree_bits), (PP, LOG_ROWS));
    let proof: Proof<Config> = bincode::deserialize(bytes).unwrap();
    assert_eq!(proof.degree_bits, LOG_ROWS);
    assert_eq!(bincode::serialize(&proof).unwrap(), bytes);
    let check = |cfg: &Config, stmt: &[u8; 191], key| {
        verify_with_preprocessed(cfg, &Step, &proof, &pair_values(stmt, PRIOR), Some(key))
    };
    check(&cfg, ENDPOINT, &vk).expect("archived statement");
    println!(
        "verified profile={} preprocessing={} statement={} proof={} bytes={}",
        hex(&id),
        hex(&sha256(&bincode::serialize(&vk.commitment).unwrap())),
        hex(&sha256(ENDPOINT)),
        hex(&sha256(bytes)),
        bytes.len()
    );
    for (field, at) in [("txid", 115), ("slot", 147), ("state", 151)] {
        let mut changed = *ENDPOINT;
        changed[at] ^= 1;
        assert!(
            check(&cfg, &changed, &vk).is_err(),
            "accepted changed {field}"
        );
        println!("rejected {field}");
    }
    for pos in [115, 147, 151] {
        let mut prior = *PRIOR;
        prior[pos] ^= 1;
        assert!(
            verify_with_preprocessed(
                &cfg,
                &Step,
                &proof,
                &pair_values(ENDPOINT, &prior),
                Some(&vk)
            )
            .is_err()
        );
    }
    println!("rejected substituted BASE txid, slot and state");
    let mut foreign = id;
    foreign[0] ^= 1;
    assert!(check(&config(foreign), ENDPOINT, &vk).is_err());
    let mut wrong = vk.clone();
    wrong.commitment = proof.commitments.trace.clone();
    assert!(check(&cfg, ENDPOINT, &wrong).is_err());
    println!("rejected changed profile and substituted preprocessing commitment");
}
#[test]
#[ignore = "explicit local transparent proof generation"]
fn generate() {
    assert_eq!(ROWS, 1 << LOG_ROWS);
    let file = path();
    assert!(!file.exists(), "refusing to overwrite {}", file.display());
    let start = Instant::now();
    let cfg = config(identity());
    let (prep, _) = setup_preprocessed(&cfg, &Step, LOG_ROWS).unwrap();
    let mut values = Vec::with_capacity(ROWS * Step.width());
    assert_eq!(
        replay(&archive("transfer"), ENDPOINT, Fault::None, |r| values
            .extend_from_slice(r)),
        0
    );
    assert_eq!(values.len(), ROWS * Step.width());
    println!(
        "constrained trace {} x {} with {} preprocessed, {:?}",
        ROWS,
        Step.width(),
        PP,
        start.elapsed()
    );
    let proof = prove_with_preprocessed(
        &cfg,
        &Step,
        RowMajorMatrix::new(values, Step.width()),
        &pair_values(ENDPOINT, PRIOR),
        Some(&prep),
    );
    let bytes = bincode::serialize(&proof).unwrap();
    println!(
        "proof created in {:?}, {} bytes",
        start.elapsed(),
        bytes.len()
    );
    verify_bytes(&bytes);
    fs::create_dir_all(file.parent().unwrap()).unwrap();
    let mut out = fs::File::create_new(&file).unwrap();
    out.write_all(&bytes).unwrap();
    out.sync_all().unwrap();
    println!("saved {}", file.display());
}
#[test]
#[ignore = "requires the saved local proof"]
fn verify_saved() {
    let bytes = fs::read(path()).unwrap();
    verify_bytes(&bytes);
}

fn base_path() -> PathBuf {
    path().with_extension("base.bin")
}
fn base_config() -> Config {
    config(sha256(&[b"BASE".as_slice(), &identity()].concat()))
}
fn verify_base(bytes: &[u8]) {
    let cfg = base_config();
    let (_, vk) = setup_preprocessed(&cfg, &sha::Archived, 13).unwrap();
    assert_eq!((vk.width, vk.degree_bits), (151, 13));
    let proof: Proof<Config> = bincode::deserialize(bytes).unwrap();
    assert_eq!(proof.degree_bits, 13);
    assert_eq!(bincode::serialize(&proof).unwrap(), bytes);
    let check = |stmt: &[u8; 191]| {
        verify_with_preprocessed(
            &cfg,
            &sha::Archived,
            &proof,
            &stmt.map(F::from_u8),
            Some(&vk),
        )
    };
    check(PRIOR).expect("BASE checkpoint");
    for i in [8, 44, 77, 83, 115, 147, 151, 187] {
        let mut changed = *PRIOR;
        changed[i] ^= 1;
        assert!(check(&changed).is_err());
    }
    assert!(check(ENDPOINT).is_err());
    println!(
        "BASE preprocessing={} statement={} proof={} bytes={} rejected eight mutations and STEP substitution",
        hex(&sha256(&bincode::serialize(&vk.commitment).unwrap())),
        hex(&sha256(PRIOR)),
        hex(&sha256(bytes)),
        bytes.len()
    );
}
#[test]
#[ignore = "explicit local fixed-history proof"]
fn generate_base() {
    let file = base_path();
    assert!(!file.exists());
    let start = Instant::now();
    let cfg = base_config();
    let (prep, _) = setup_preprocessed(&cfg, &sha::Archived, 13).unwrap();
    let trace = sha::archived_trace();
    println!("BASE trace 8192 x {} {:?}", trace.width, start.elapsed());
    let proof = prove_with_preprocessed(
        &cfg,
        &sha::Archived,
        trace,
        &PRIOR.map(F::from_u8),
        Some(&prep),
    );
    let bytes = bincode::serialize(&proof).unwrap();
    println!("BASE serialized {:?}", start.elapsed());
    verify_base(&bytes);
    fs::create_dir_all(file.parent().unwrap()).unwrap();
    let mut out = fs::File::create_new(&file).unwrap();
    out.write_all(&bytes).unwrap();
    out.sync_all().unwrap();
}
#[test]
#[ignore = "requires both saved proofs"]
fn verify_pair() {
    // A conjunction of independent proofs sharing one canonical checkpoint.
    // No recursive verifier is implied.
    verify_base(&fs::read(base_path()).unwrap());
    verify_bytes(&fs::read(path()).unwrap());
}
