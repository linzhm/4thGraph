mod air;
mod statement;

use std::{env, fs, time::Instant};

use p3_baby_bear::BabyBear as F;
use p3_challenger::{HashChallenger, SerializingChallenger32};
use p3_commit::ExtensionMmcs;
use p3_dft::Radix2DitParallel;
use p3_field::{PrimeField32, extension::BinomialExtensionField};
use p3_fri::{FriParameters, TwoAdicFriPcs};
use p3_merkle_tree::MerkleTreeMmcs;
use p3_sha256::Sha256;
use p3_symmetric::{CryptographicHasher, PseudoCompressionFunction};
use p3_uni_stark::{Proof, StarkConfig, prove, verify};

use air::{StreetAir, matrix};
use statement::{ACTIONS, STATE, cells, decode, fields};

const LOG_BLOWUP: usize = 3;
const QUERIES: usize = 64;
type Hash = [u8; 32];

#[derive(Clone, Copy, Debug)]
struct Leaf;
impl CryptographicHasher<F, Hash> for Leaf {
    fn hash_iter<I: IntoIterator<Item = F>>(&self, values: I) -> Hash {
        let coefficients = values
            .into_iter()
            .flat_map(|v| v.as_canonical_u32().to_le_bytes());
        Sha256.hash_iter([0].into_iter().chain(coefficients))
    }
}

#[derive(Clone, Copy, Debug)]
struct Node;
impl PseudoCompressionFunction<Hash, 2> for Node {
    fn compress(&self, [left, right]: [Hash; 2]) -> Hash {
        Sha256.hash_iter([1].into_iter().chain(left).chain(right))
    }
}

type Mmcs = MerkleTreeMmcs<F, u8, Leaf, Node, 2, 32>;
type Challenge = BinomialExtensionField<F, 4>;
type Pcs = TwoAdicFriPcs<F, Radix2DitParallel<F>, Mmcs, ExtensionMmcs<F, Challenge, Mmcs>>;
type Challenger = SerializingChallenger32<F, HashChallenger<u8, Sha256, 32>>;
type Config = StarkConfig<Pcs, Challenge, Challenger>;

fn config() -> Config {
    let mmcs = Mmcs::new(Leaf, Node, 0);
    let params = FriParameters {
        log_blowup: LOG_BLOWUP,
        log_final_poly_len: 0,
        max_log_arity: 1,
        num_queries: QUERIES,
        commit_proof_of_work_bits: 0,
        query_proof_of_work_bits: 0,
        mmcs: ExtensionMmcs::new(mmcs),
    };
    Config::new(
        Pcs::new(Radix2DitParallel::default(), mmcs, params),
        Challenger::from_hasher(b"4thgraph/poker/street-stark-exp1".to_vec(), Sha256),
    )
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = env::args().skip(1).collect();
    let [command, statement_file, proof_file, others @ ..] = args.as_slice() else {
        return Err("usage: prove STATEMENT PROOF TRACE | verify STATEMENT PROOF".into());
    };
    let public = decode(&fs::read(statement_file)?)?;
    let inputs = fields(&public);
    let config = config();
    let started = Instant::now();
    match (command.as_str(), others) {
        ("prove", [trace_file]) => {
            let bytes = fs::read(trace_file)?;
            if bytes.len() != (ACTIONS + 1) * STATE * 8 {
                return Err("wrong Forth trace length".into());
            }
            let states = cells(&bytes);
            if states.iter().any(|&v| v >= 1 << statement::BITS) {
                return Err("out-of-range trace cell".into());
            }
            let trace = matrix(&states, &public);
            let start = Instant::now();
            let proof = prove(&config, &StreetAir, trace, &inputs);
            let elapsed = start.elapsed();
            let packet = postcard::to_allocvec(&proof)?;
            fs::write(proof_file, &packet)?;
            println!(
                "prove_ms={:.3} proof_bytes={} trace_columns={} trace_rows={} quotient_chunks={} fri_rounds={} queries={}",
                elapsed.as_secs_f64() * 1e3,
                packet.len(),
                air::WIDTH,
                1 << proof.degree_bits,
                proof.opened_values.quotient_chunks.len(),
                proof.opening_proof.commit_phase_commits.len(),
                proof.opening_proof.query_proofs.len()
            );
        }
        ("verify", []) => {
            let packet = fs::read(proof_file)?;
            let (proof, rest) = postcard::take_from_bytes::<Proof<Config>>(&packet)?;
            if !rest.is_empty() {
                return Err("trailing bytes in proof".into());
            }
            if proof.degree_bits != statement::ROWS.ilog2() as usize {
                return Err("wrong trace degree for this AIR".into());
            }
            let start = Instant::now();
            verify(&config, &StreetAir, &proof, &inputs)?;
            println!("verify_ms={:.3}", start.elapsed().as_secs_f64() * 1e3);
        }
        _ => return Err("usage: prove STATEMENT PROOF TRACE | verify STATEMENT PROOF".into()),
    }
    println!("cli_ms={:.3}", started.elapsed().as_secs_f64() * 1e3);
    Ok(())
}
