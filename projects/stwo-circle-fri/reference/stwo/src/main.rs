use serde_json::{json, Value};
use std::collections::BTreeSet;
use stwo::core::air::{accumulation::PointEvaluationAccumulator, Component};
use stwo::core::channel::{Blake2sChannel, Channel};
use stwo::core::circle::CirclePoint;
use stwo::core::constraints::coset_vanishing;
use stwo::core::fields::{m31::BaseField, qm31::QM31};
use stwo::core::fri::FriConfig;
use stwo::core::pcs::{CommitmentSchemeVerifier, PcsConfig, TreeVec};
use stwo::core::poly::circle::CanonicCoset;
use stwo::core::utils::bit_reverse_index;
use stwo::core::vcs_lifted::blake2_merkle::Blake2sMerkleChannel;
use stwo::core::verifier::{self, VerificationError};
use stwo::prover::backend::CpuBackend;
use stwo::prover::poly::circle::{CircleEvaluation, PolyOps};
use stwo::prover::{
    prove_ex, CommitmentSchemeProver, ComponentProver, DomainEvaluationAccumulator, Trace,
};

// The same square AIR relation as in the archived four-row experiment,
// with a larger trace and independently verified multiquery openings.
const PROFILE: &str = "stwo-2.3.0-blake2s-circle-square-air-multiquery-v1";
const LOG_BOUND: u32 = 8;
const LOG_BLOWUP: u32 = 2;
const COMPOSITION_LOG: u32 = LOG_BOUND + 1;
const LOG_DOMAIN: u32 = LOG_BOUND + LOG_BLOWUP;
const QUERIES: usize = 32;
const POW_BITS: u32 = 16;

struct SquareAir(BaseField);

impl Component for SquareAir {
    fn n_constraints(&self) -> usize {
        1
    }

    fn max_constraint_log_degree_bound(&self) -> u32 {
        COMPOSITION_LOG
    }

    fn trace_log_degree_bounds(&self) -> TreeVec<Vec<u32>> {
        TreeVec::new(vec![vec![], vec![LOG_BOUND; 2]])
    }

    fn preprocessed_column_indices(&self) -> Vec<usize> {
        vec![]
    }

    fn mask_points(
        &self,
        point: CirclePoint<QM31>,
        _: u32,
    ) -> TreeVec<Vec<Vec<CirclePoint<QM31>>>> {
        TreeVec::new(vec![vec![], vec![vec![point]; 2]])
    }

    fn evaluate_constraint_quotients_at_point(
        &self,
        point: CirclePoint<QM31>,
        values: &TreeVec<Vec<Vec<QM31>>>,
        accumulator: &mut PointEvaluationAccumulator,
        _: u32,
    ) {
        let a = values[1][0][0];
        let b = values[1][1][0];
        let vanishing = coset_vanishing(CanonicCoset::new(LOG_BOUND).coset, point);
        accumulator.accumulate((b - a * a - self.0) / vanishing);
    }
}

impl ComponentProver<CpuBackend> for SquareAir {
    fn evaluate_constraint_quotients_on_domain(
        &self,
        trace: &Trace<'_, CpuBackend>,
        accumulator: &mut DomainEvaluationAccumulator<CpuBackend>,
    ) {
        let committed = trace.polys[1][0].evals.domain;
        let domain = committed.split(LOG_BLOWUP - 1).0;
        assert_eq!(domain.log_size(), COMPOSITION_LOG);
        let [mut output] = accumulator.columns([(COMPOSITION_LOG, 1)]);
        let coset = CanonicCoset::new(LOG_BOUND).coset;
        for (i, (&a, &b)) in trace.polys[1][0]
            .evals
            .values
            .iter()
            .zip(&trace.polys[1][1].evals.values)
            .take(domain.size())
            .enumerate()
        {
            let point = domain.at(bit_reverse_index(i, COMPOSITION_LOG));
            let value = (b - a * a - self.0) / coset_vanishing(coset, point);
            output.accumulate(i, QM31::from(value));
        }
    }
}

/// Native lifted trees are binary and un-packed for this fold-step-one
/// profile. Count only the missing siblings of the authenticated leaves.
fn frontier_hashes(leaves: &BTreeSet<usize>, depth: u32) -> usize {
    assert!(leaves.iter().all(|p| *p < (1usize << depth)));
    let mut frontier = leaves.clone();
    let mut hashes = 0;
    for _ in 0..depth {
        hashes += frontier
            .iter()
            .filter(|i| !frontier.contains(&(*i ^ 1)))
            .count();
        frontier = frontier.into_iter().map(|i| i >> 1).collect();
    }
    hashes
}

fn tree_metrics(name: &str, leaves: &BTreeSet<usize>, depth: u32, observed: usize) -> Value {
    let expected = frontier_hashes(leaves, depth);
    assert_eq!(observed, expected, "native frontier count for {name}");
    let independent = leaves.len() * depth as usize;
    json!({
        "tree": name,
        "depth": depth,
        "opened_leaves": leaves.len(),
        "independent_path_hashes": independent,
        "native_frontier_hashes": observed,
        "hash_bytes_saved": (independent - observed) * 32,
    })
}

fn measure(
    seed: u32,
    offset: u32,
    export_frontier: bool,
) -> Result<Value, Box<dyn std::error::Error>> {
    let config = PcsConfig {
        pow_bits: POW_BITS,
        fri_config: FriConfig::new(0, LOG_BLOWUP, QUERIES, 1),
        lifting_log_size: None,
    };
    let channel_for = |public_offset: u32| {
        let mut channel = Blake2sChannel::default();
        config.mix_into(&mut channel);
        channel.mix_u32s(&[public_offset]);
        channel
    };
    let air = SquareAir(BaseField::from_u32_unchecked(offset));
    let mut channel = channel_for(offset);
    let twiddles = CpuBackend::precompute_twiddles(CanonicCoset::new(LOG_DOMAIN).half_coset());
    let mut prover =
        CommitmentSchemeProver::<CpuBackend, Blake2sMerkleChannel>::new(config, &twiddles);
    prover.tree_builder().commit(&mut channel);
    let domain = CanonicCoset::new(LOG_BOUND).circle_domain();
    let (a, b): (Vec<_>, Vec<_>) = (0..domain.size())
        .map(|i| {
            let value = BaseField::from_u32_unchecked((i as u32 + seed).pow(3));
            (value, value * value + air.0)
        })
        .unzip();
    let mut tree = prover.tree_builder();
    tree.extend_evals(vec![
        CircleEvaluation::new(domain, a),
        CircleEvaluation::new(domain, b),
    ]);
    tree.commit(&mut channel);
    let result = prove_ex(&[&air], &mut channel, prover, false)?;
    let proof = result.proof;
    let make_verifier = |statement_offset: u32| {
        let mut channel = channel_for(statement_offset);
        let mut verifier = CommitmentSchemeVerifier::<Blake2sMerkleChannel>::new(config);
        verifier.commit(proof.commitments[0], &[], &mut channel);
        verifier.commit(proof.commitments[1], &[LOG_BOUND; 2], &mut channel);
        (channel, verifier)
    };
    let (mut channel, mut verifier) = make_verifier(offset);
    verifier::verify(&[&air], &mut channel, &mut verifier, proof.clone())?;
    let (mut channel, mut verifier) = make_verifier(if offset == 7 { 11 } else { 7 });
    assert!(matches!(
        verifier::verify(
            &[&SquareAir(BaseField::from_u32_unchecked(if offset == 7 {
                11
            } else {
                7
            }))],
            &mut channel,
            &mut verifier,
            proof.clone(),
        ),
        Err(VerificationError::OodsNotMatching)
    ));
    let locations = result.aux.unsorted_query_locations;
    assert_eq!(locations.len(), QUERIES);
    let positions: BTreeSet<_> = locations.into_iter().collect();
    assert!(positions.len() > 1);
    let mut metrics = vec![];
    for (index, name) in [(1, "trace"), (2, "composition")] {
        metrics.push(tree_metrics(
            name,
            &positions,
            LOG_DOMAIN,
            proof.decommitments[index].hash_witness.len(),
        ));
    }
    let depth_for = |layer: u32| LOG_DOMAIN - layer;
    for (layer, fri) in std::iter::once(&proof.fri_proof.first_layer)
        .chain(proof.fri_proof.inner_layers.iter())
        .enumerate()
    {
        let opened: BTreeSet<_> = positions
            .iter()
            .flat_map(|i| {
                let base = (*i >> layer) & !1;
                [base, base + 1]
            })
            .collect();
        metrics.push(tree_metrics(
            &format!("fri_{layer}"),
            &opened,
            depth_for(layer as u32),
            fri.decommitment.hash_witness.len(),
        ));
    }
    // Export a two-leaf path for an actual first-layer query. This is
    // separate from the native proof; the Script benchmark pins the root.
    let pair_start = positions.first().unwrap() & !1;
    let first_aux = &result.aux.fri.first_layer;
    let leaves = [pair_start, pair_start + 1].map(|p| {
        first_aux.all_values[0][&p]
            .to_m31_array()
            .map(|value| value.0)
    });
    let siblings = (1..LOG_DOMAIN)
        .map(|level| {
            first_aux.decommitment.all_node_values[level as usize][&((pair_start >> level) ^ 1)]
                .to_string()
        })
        .collect::<Vec<_>>();
    let mut report = json!({
        "seed": seed, "offset": offset,
        "trace_root": proof.commitments[1].to_string(),
        "distinct_queries": positions.len(), "matched": "accept", "other_offset": "reject",
        "trees": metrics,
        "first_layer_pair": {
            "left_position": pair_start,
            "root": proof.fri_proof.first_layer.commitment.to_string(),
            "leaves": leaves,
            "upper_siblings": siblings,
        },
    });
    if export_frontier {
        let opened = positions
            .iter()
            .flat_map(|i| {
                let left = *i & !1;
                [left, left + 1]
            })
            .collect::<BTreeSet<_>>();
        assert_eq!(opened.len(), first_aux.all_values[0].len());
        report["first_layer_frontier"] = json!({
            "query_positions": positions,
            "rows": opened.iter().map(|i| {
                [json!(i), json!(first_aux.all_values[0][i].to_m31_array().map(|x| x.0))]
            }).collect::<Vec<_>>(),
            "root": proof.fri_proof.first_layer.commitment.to_string(),
            "hash_witness": proof.fri_proof.first_layer.decommitment.hash_witness.iter()
                .map(|digest| digest.to_string()).collect::<Vec<_>>(),
        });
    }
    for counter in [
        "independent_path_hashes",
        "native_frontier_hashes",
        "hash_bytes_saved",
    ] {
        report[counter] = json!(metrics
            .iter()
            .map(|tree| tree[counter].as_u64().unwrap())
            .sum::<u64>());
    }
    Ok(report)
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args = std::env::args().skip(1).collect::<Vec<_>>();
    let export_frontier = match args.as_slice() {
        [] => false,
        [mode] if mode == "--frontier" => true,
        _ => return Err("expected no arguments or --frontier".into()),
    };
    let cases = [
        measure(1, 7, export_frontier)?,
        measure(2, 11, export_frontier)?,
    ];
    assert_ne!(cases[0]["trace_root"], cases[1]["trace_root"]);
    println!(
        "{}",
        serde_json::to_string_pretty(&json!({
            "profile": PROFILE, "trace_log_size": LOG_BOUND, "query_log_size": LOG_DOMAIN,
            "log_blowup": LOG_BLOWUP, "queries": QUERIES, "pow_bits": POW_BITS,
            "nominal_fri_plus_grinding_bits": LOG_BLOWUP as usize * QUERIES + POW_BITS as usize,
            "cases": cases,
        }))?
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn binary_frontier_counts_shared_and_missing_siblings() {
        assert_eq!(frontier_hashes(&BTreeSet::new(), 3), 0);
        assert_eq!(frontier_hashes(&BTreeSet::from([0]), 3), 3);
        assert_eq!(frontier_hashes(&BTreeSet::from([0, 1]), 3), 2);
        assert_eq!(frontier_hashes(&BTreeSet::from([0, 4]), 3), 4);
        assert_eq!(frontier_hashes(&(0..8).collect(), 3), 0);
    }
}
