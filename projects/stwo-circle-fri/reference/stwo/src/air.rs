use serde_json::json;
use stwo::core::air::{accumulation::PointEvaluationAccumulator, Component};
use stwo::core::channel::{Blake2sChannel, Channel, MerkleChannel};
use stwo::core::circle::CirclePoint;
use stwo::core::constraints::coset_vanishing;
use stwo::core::fields::{m31::BaseField, qm31::QM31};
use stwo::core::fri::FriConfig;
use stwo::core::pcs::quotients::{fri_answers, PointSample};
use stwo::core::pcs::{CommitmentSchemeVerifier, PcsConfig, TreeVec};
use stwo::core::poly::circle::CanonicCoset;
use stwo::core::queries::draw_queries;
use stwo::core::utils::bit_reverse_index;
use stwo::core::vcs::blake2_hash::Blake2sHash;
use stwo::core::vcs_lifted::blake2_merkle::Blake2sMerkleChannel;
use stwo::core::verifier::{self, VerificationError};
use stwo::prover::backend::CpuBackend;
use stwo::prover::poly::circle::{CircleEvaluation, PolyOps};
use stwo::prover::{
    prove_ex, CommitmentSchemeProver, ComponentProver, DomainEvaluationAccumulator, Trace,
};

use super::{limbs, LOG_BLOWUP, LOG_BOUND, LOG_DOMAIN};

const PROFILE: &str = "stwo-2.3.0-blake2s-circle-square-air-log2-v1";
const PUBLIC_OFFSET: u32 = 7;
const COMPOSITION_LOG: u32 = LOG_BOUND + 1;
const COMPOSITION_COLUMNS: usize = 8;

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
        let domain = trace.polys[1][0].evals.domain;
        assert_eq!(domain.log_size(), COMPOSITION_LOG);
        let [mut output] = accumulator.columns([(COMPOSITION_LOG, 1)]);
        let coset = CanonicCoset::new(LOG_BOUND).coset;
        for (i, (&a, &b)) in trace.polys[1][0]
            .evals
            .values
            .iter()
            .zip(&trace.polys[1][1].evals.values)
            .enumerate()
        {
            let point = domain.at(bit_reverse_index(i, COMPOSITION_LOG));
            let value = (b - a * a - self.0) / coset_vanishing(coset, point);
            output.accumulate(i, QM31::from(value));
        }
    }
}

fn initial_channel(config: PcsConfig, offset: u32) -> (Blake2sHash, Blake2sChannel) {
    let mut channel = Blake2sChannel::default();
    config.mix_into(&mut channel);
    let config_digest = channel.digest();
    channel.mix_u32s(&[offset]);
    (config_digest, channel)
}

pub fn fixture(trace_a: [u32; 4]) -> Result<(), Box<dyn std::error::Error>> {
    let config = PcsConfig {
        pow_bits: 0,
        fri_config: FriConfig::new(0, LOG_BLOWUP, 1, 1),
        lifting_log_size: None,
    };
    let air = SquareAir(BaseField::from_u32_unchecked(PUBLIC_OFFSET));
    let (config_digest, mut channel) = initial_channel(config, PUBLIC_OFFSET);
    let public_digest = channel.digest();
    let twiddles = CpuBackend::precompute_twiddles(CanonicCoset::new(LOG_DOMAIN).half_coset());
    let mut prover =
        CommitmentSchemeProver::<CpuBackend, Blake2sMerkleChannel>::new(config, &twiddles);
    prover.tree_builder().commit(&mut channel);
    let domain = CanonicCoset::new(LOG_BOUND).circle_domain();
    let a = trace_a.map(BaseField::from_u32_unchecked);
    let b = a.map(|value| value * value + air.0);
    let mut tree = prover.tree_builder();
    tree.extend_evals(vec![
        CircleEvaluation::new(domain, a.to_vec()),
        CircleEvaluation::new(domain, b.to_vec()),
    ]);
    tree.commit(&mut channel);
    let result = prove_ex(&[&air], &mut channel, prover, false)?;
    let proof = result.proof;
    let [preprocessed, trace, composition] = proof.commitments[..] else {
        panic!("expected three STARK trees");
    };
    let [query] = result.aux.unsorted_query_locations[..] else {
        panic!("expected one query");
    };
    let [inner] = &proof.fri_proof.inner_layers[..] else {
        panic!("expected one inner FRI layer");
    };
    let [last] = proof.fri_proof.last_layer_poly[..] else {
        panic!("expected a final FRI constant");
    };
    assert_eq!(proof.proof_of_work, 0);

    let new_verifier = || {
        let (_, mut channel) = initial_channel(config, PUBLIC_OFFSET);
        let mut verifier = CommitmentSchemeVerifier::<Blake2sMerkleChannel>::new(config);
        verifier.commit(preprocessed, &[], &mut channel);
        verifier.commit(trace, &[LOG_BOUND; 2], &mut channel);
        (channel, verifier)
    };
    let (mut changed_channel, mut changed_verifier) = new_verifier();
    let mut changed = proof.clone();
    changed.0.sampled_values[1][1][0] += BaseField::from_u32_unchecked(1);
    assert!(matches!(
        verifier::verify(
            &[&air],
            &mut changed_channel,
            &mut changed_verifier,
            changed
        ),
        Err(VerificationError::OodsNotMatching)
    ));
    let (mut channel, mut verifier) = new_verifier();
    verifier::verify(&[&air], &mut channel, &mut verifier, proof.clone())?;

    let (_, mut channel) = initial_channel(config, PUBLIC_OFFSET);
    Blake2sMerkleChannel::mix_root(&mut channel, preprocessed);
    Blake2sMerkleChannel::mix_root(&mut channel, trace);
    let trace_digest = channel.digest();
    let composition_alpha = channel.draw_secure_felt();
    Blake2sMerkleChannel::mix_root(&mut channel, composition);
    let composition_digest = channel.digest();
    let point = CirclePoint::<QM31>::get_random_point(&mut channel);
    let mut accumulator = PointEvaluationAccumulator::new(composition_alpha);
    air.evaluate_constraint_quotients_at_point(
        point,
        &proof.sampled_values,
        &mut accumulator,
        LOG_BOUND,
    );
    let air_quotient = accumulator.finalize();
    assert_ne!(air_quotient, QM31::default());
    channel.mix_felts(&proof.sampled_values.clone().flatten_cols());
    let prefix_digest = channel.digest();
    let quotient_alpha = channel.draw_secure_felt();
    let samples = proof.sampled_values.clone().map_cols(|values| {
        values
            .into_iter()
            .map(|value| PointSample { point, value })
            .collect()
    });
    let answers = fri_answers(
        TreeVec::new(vec![
            vec![],
            vec![LOG_DOMAIN; 2],
            vec![LOG_DOMAIN; COMPOSITION_COLUMNS],
        ]),
        samples,
        quotient_alpha,
        &[query],
        proof.queried_values.clone(),
        LOG_DOMAIN,
    )?;
    Blake2sMerkleChannel::mix_root(&mut channel, proof.fri_proof.first_layer.commitment);
    let circle_alpha = channel.draw_secure_felt();
    Blake2sMerkleChannel::mix_root(&mut channel, inner.commitment);
    let line_alpha = channel.draw_secure_felt();
    channel.mix_felts(&[last]);
    channel.mix_u64(proof.proof_of_work);
    let query_digest = channel.digest();
    assert_eq!(draw_queries(&mut channel, LOG_DOMAIN, 1), [query]);

    let fixture = json!({
        "statement": {
            "profile": PROFILE,
            "offset": PUBLIC_OFFSET,
            "trace_root": trace.to_string(),
            "composition_root": composition.to_string(),
            "samples": proof.sampled_values.iter().skip(1).map(|columns| {
                columns.iter().map(|column| limbs(column[0])).collect::<Vec<_>>()
            }).collect::<Vec<_>>(),
            "circle_root": proof.fri_proof.first_layer.commitment.to_string(),
            "line_root": inner.commitment.to_string(),
            "final_constant": limbs(last),
        },
        "native_proof": proof,
        "reference": {
            "air_quotient": limbs(air_quotient),
            "config_digest": config_digest.to_string(),
            "public_digest": public_digest.to_string(),
            "trace_digest": trace_digest.to_string(),
            "composition_digest": composition_digest.to_string(),
            "composition_alpha": limbs(composition_alpha),
            "sample_point": [limbs(point.x), limbs(point.y)],
            "prefix_digest": prefix_digest.to_string(),
            "quotient_alpha": limbs(quotient_alpha),
            "circle_alpha": limbs(circle_alpha),
            "line_alpha": limbs(line_alpha),
            "query_digest": query_digest.to_string(),
            "query": query,
            "rows": proof.queried_values.iter().skip(1).map(|columns| {
                columns.iter().map(|column| column[0].0).collect::<Vec<_>>()
            }).collect::<Vec<_>>(),
            "fri_answer": limbs(answers[0]),
        },
    });
    println!("{}", serde_json::to_string_pretty(&fixture)?);
    Ok(())
}

#[cfg(test)]
mod archived_statement_tests {
    use serde_json::Value;
    use stwo::core::proof::StarkProof;
    use stwo::core::vcs::blake2_hash::Blake2sHasher;
    use stwo::core::vcs_lifted::blake2_merkle::Blake2sMerkleHasher;

    use super::*;

    type NativeProof = StarkProof<Blake2sMerkleHasher>;

    fn fixtures() -> [Value; 2] {
        [
            include_str!("../../../versions/v0.3.0/fixture.json"),
            include_str!("../../../versions/v0.5.0/alternate-fixture.json"),
        ]
        .map(|source| serde_json::from_str(source).unwrap())
    }

    fn profile_config() -> PcsConfig {
        PcsConfig {
            pow_bits: 0,
            fri_config: FriConfig::new(0, LOG_BLOWUP, 1, 1),
            lifting_log_size: None,
        }
    }

    fn verify_archived_statement(
        statement: &Value,
        proof: NativeProof,
    ) -> Result<(), VerificationError> {
        let config = profile_config();
        assert_eq!(statement["profile"], PROFILE);
        assert_eq!(proof.config, config);
        let offset = u32::try_from(statement["offset"].as_u64().unwrap()).unwrap();
        let trace_hex = statement["trace_root"].as_str().unwrap();
        let mut trace_root = [0; 32];
        assert_eq!(trace_hex.len(), 2 * trace_root.len());
        for (i, byte) in trace_root.iter_mut().enumerate() {
            *byte = u8::from_str_radix(&trace_hex[i * 2..i * 2 + 2], 16).unwrap();
        }
        let (_, mut channel) = initial_channel(config, offset);
        let mut pcs = CommitmentSchemeVerifier::<Blake2sMerkleChannel>::new(config);
        pcs.commit(Blake2sHasher::hash(&[]), &[], &mut channel);
        pcs.commit(Blake2sHash(trace_root), &[LOG_BOUND; 2], &mut channel);
        let air = SquareAir(BaseField::from_u32_unchecked(offset));
        verifier::verify(&[&air], &mut channel, &mut pcs, proof)
    }

    #[test]
    fn sdk_proof_and_profile_round_trip() {
        for fixture in fixtures() {
            let encoded = serde_json::to_vec(&fixture["native_proof"]).unwrap();
            let proof: NativeProof = serde_json::from_slice(&encoded).unwrap();
            assert_eq!(
                serde_json::to_value(&proof).unwrap(),
                fixture["native_proof"]
            );
            let encoded = serde_json::to_vec(&fixture["native_proof"]["config"]).unwrap();
            let config: PcsConfig = serde_json::from_slice(&encoded).unwrap();
            assert_eq!(config, profile_config());
            assert_eq!(
                serde_json::to_value(config).unwrap(),
                fixture["native_proof"]["config"]
            );
        }
    }

    #[test]
    fn sdk_rejects_other_valid_proof_under_the_public_trace_statement() {
        let [first, second] = fixtures();
        assert_ne!(
            first["statement"]["trace_root"],
            second["statement"]["trace_root"]
        );
        for (own, other) in [(&first, &second), (&second, &first)] {
            let proof: NativeProof = serde_json::from_value(own["native_proof"].clone()).unwrap();
            verify_archived_statement(&own["statement"], proof.clone()).unwrap();
            assert!(verify_archived_statement(&other["statement"], proof).is_err());
        }
    }
}
