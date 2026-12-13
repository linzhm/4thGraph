mod air;

use serde_json::json;
use stwo::core::channel::{Blake2sChannel, Channel, MerkleChannel};
use stwo::core::circle::{CirclePoint, Coset};
use stwo::core::fields::m31::BaseField;
use stwo::core::fields::qm31::QM31;
use stwo::core::fri::{
    fold_circle_into_line, fold_line, CirclePolyDegreeBound, FriConfig, FriVerifier,
};
use stwo::core::pcs::quotients::{fri_answers, PointSample};
use stwo::core::pcs::{CommitmentSchemeVerifier, PcsConfig, TreeVec};
use stwo::core::poly::circle::{CanonicCoset, CircleDomain};
use stwo::core::poly::line::LineDomain;
use stwo::core::queries::draw_queries;
use stwo::core::utils::bit_reverse_index;
use stwo::core::vcs_lifted::blake2_merkle::Blake2sMerkleChannel;
use stwo::core::verifier::VerificationError;
use stwo::prover::backend::CpuBackend;
use stwo::prover::fri::FriProver;
use stwo::prover::pcs::CommitmentSchemeProver;
use stwo::prover::poly::circle::{CircleEvaluation, PolyOps, SecureEvaluation};

const LOG_BOUND: u32 = 2;
const LOG_BLOWUP: u32 = 1;
const LOG_DOMAIN: u32 = LOG_BOUND + LOG_BLOWUP;
const PROFILE: &str = "stwo-2.3.0-blake2s-circle-fri-log2-v1";
const PCS_PROFILE: &str = "stwo-2.3.0-blake2s-circle-pcs-log2-v1";
const COEFFICIENTS: [QM31; 4] = [
    QM31::from_u32_unchecked(1, 2, 3, 4),
    QM31::from_u32_unchecked(5, 6, 7, 8),
    QM31::from_u32_unchecked(9, 10, 11, 12),
    QM31::from_u32_unchecked(13, 14, 15, 16),
];

type Prover<'a> = FriProver<'a, CpuBackend, Blake2sMerkleChannel>;
type Verifier = FriVerifier<Blake2sMerkleChannel>;

fn limbs(value: QM31) -> [u32; 4] {
    value.to_m31_array().map(|limb| limb.0)
}

fn polynomial_evaluations(domain: CircleDomain) -> Vec<QM31> {
    let [a, b, c, d] = COEFFICIENTS;
    (0..domain.size())
        .map(|position| {
            let point = domain.at(bit_reverse_index(position, domain.log_size()));
            a + b * point.x + c * point.y + d * (point.x * point.y)
        })
        .collect()
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    match std::env::args().skip(1).collect::<Vec<_>>().as_slice() {
        [] => fri_fixture(),
        [mode] if mode == "--pcs" => pcs_fixture(),
        [mode] if mode == "--air" => air::fixture([1, 2, 4, 8]),
        [mode] if mode == "--air-alternate" => air::fixture([2, 3, 5, 13]),
        _ => Err("expected no arguments, --pcs, --air, or --air-alternate".into()),
    }
}

fn fri_fixture() -> Result<(), Box<dyn std::error::Error>> {
    let config = FriConfig::new(0, LOG_BLOWUP, 1, 1);
    let bound = CirclePolyDegreeBound::new(LOG_BOUND);
    let domain = CanonicCoset::new(LOG_DOMAIN).circle_domain();
    let values = polynomial_evaluations(domain);
    let column = SecureEvaluation::new(domain, values.clone().into_iter().collect());
    let twiddles = CpuBackend::precompute_twiddles(domain.half_coset);
    let mut prover_channel = Blake2sChannel::default();
    let output = Prover::commit(&mut prover_channel, config, &column, &twiddles)
        .decommit(&mut prover_channel);
    let [query] = output.query_positions[..] else {
        panic!("expected one query");
    };
    let proof = output.fri_proof.proof;
    let [inner] = &proof.inner_layers[..] else {
        panic!("expected one inner layer");
    };
    let [last] = proof.last_layer_poly[..] else {
        panic!("expected a constant last layer");
    };
    let mut verifier_channel = Blake2sChannel::default();
    let mut verifier = Verifier::commit(&mut verifier_channel, config, proof.clone(), bound)?;
    assert_eq!(
        verifier.sample_query_positions(&mut verifier_channel),
        [query]
    );
    verifier.decommit(vec![values[query]])?;

    let mut transcript = Blake2sChannel::default();
    Blake2sMerkleChannel::mix_root(&mut transcript, proof.first_layer.commitment);
    let circle_alpha = transcript.draw_secure_felt();
    Blake2sMerkleChannel::mix_root(&mut transcript, inner.commitment);
    let line_alpha = transcript.draw_secure_felt();
    let folded = fold_circle_into_line(&values, domain, circle_alpha);
    let line_domain = LineDomain::new(Coset::half_odds(LOG_DOMAIN - 1));
    let (_, final_values) = fold_line(&folded, line_domain, line_alpha);
    assert!(final_values.iter().all(|value| *value == last));
    let circle_point = domain.at(bit_reverse_index(query & !1, LOG_DOMAIN));
    let line_x = line_domain.at(bit_reverse_index((query >> 1) & !1, LOG_DOMAIN - 1));

    let fixture = json!({
        "statement": {
            "profile": PROFILE,
            "circle_root": proof.first_layer.commitment.to_string(),
            "line_root": inner.commitment.to_string(),
            "final_constant": limbs(last),
            "query_value": limbs(values[query]),
        },
        "native_proof": proof,
        "reference": {
            "query": query,
            "circle_point": [circle_point.x.0, circle_point.y.0],
            "line_x": line_x.0,
            "circle_alpha": limbs(circle_alpha),
            "line_alpha": limbs(line_alpha),
            "circle_fold": limbs(folded[query >> 1]),
            "coefficients": (COEFFICIENTS.map(limbs)),
        },
    });
    println!("{}", serde_json::to_string_pretty(&fixture)?);
    Ok(())
}

fn pcs_fixture() -> Result<(), Box<dyn std::error::Error>> {
    let config = PcsConfig {
        pow_bits: 0,
        fri_config: FriConfig::new(0, LOG_BLOWUP, 1, 1),
        lifting_log_size: None,
    };
    let domain = CanonicCoset::new(LOG_DOMAIN).circle_domain();
    let trace_domain = CanonicCoset::new(LOG_BOUND).circle_domain();
    let trace = polynomial_evaluations(trace_domain);
    let columns = (0..4).map(|i| {
        CircleEvaluation::new(
            trace_domain,
            trace.iter().map(|value| value.to_m31_array()[i]).collect(),
        )
    });
    let twiddles = CpuBackend::precompute_twiddles(domain.half_coset);
    let mut prover =
        CommitmentSchemeProver::<CpuBackend, Blake2sMerkleChannel>::new(config, &twiddles);
    let mut channel = Blake2sChannel::default();
    config.mix_into(&mut channel);
    let config_digest = channel.digest();
    let mut tree = prover.tree_builder();
    tree.extend_evals(columns.collect());
    tree.commit(&mut channel);
    let root_digest = channel.digest();
    let sample_point = CirclePoint::<QM31>::get_random_point(&mut channel);
    let points = TreeVec::new(vec![vec![vec![sample_point]; 4]]);
    let output = prover.prove_values(points.clone(), &mut channel);
    let proof = output.proof;
    let [root] = proof.commitments[..] else {
        panic!("expected one PCS tree");
    };
    let [query] = output.aux.unsorted_query_locations[..] else {
        panic!("expected one query");
    };
    let [inner] = &proof.fri_proof.inner_layers[..] else {
        panic!("expected one inner layer");
    };
    let [last] = proof.fri_proof.last_layer_poly[..] else {
        panic!("expected a final constant");
    };
    assert_eq!(proof.proof_of_work, 0);

    let mut channel = Blake2sChannel::default();
    config.mix_into(&mut channel);
    let mut verifier = CommitmentSchemeVerifier::<Blake2sMerkleChannel>::new(config);
    verifier.commit(root, &[LOG_BOUND; 4], &mut channel);
    assert_eq!(
        CirclePoint::<QM31>::get_random_point(&mut channel),
        sample_point
    );
    let mut changed_channel = channel.clone();
    verifier.verify_values(points.clone(), proof.clone(), &mut channel)?;
    let mut changed = proof.clone();
    changed.queried_values[0][0][0] += BaseField::from_u32_unchecked(1);
    assert!(matches!(
        verifier.verify_values(points.clone(), changed, &mut changed_channel),
        Err(VerificationError::Merkle(_))
    ));

    // Export independently observed intermediate values from the pinned verifier primitives.
    let mut channel = Blake2sChannel::default();
    channel.update_digest(root_digest);
    channel.mix_felts(&proof.sampled_values.clone().flatten_cols());
    let prefix_digest = channel.digest();
    let alpha = channel.draw_secure_felt();
    let samples = points
        .zip_cols(proof.sampled_values.clone())
        .map_cols(|(points, values)| {
            points
                .into_iter()
                .zip(values)
                .map(|(point, value)| PointSample { point, value })
                .collect()
        });
    let answers = fri_answers(
        TreeVec::new(vec![vec![LOG_DOMAIN; 4]]),
        samples,
        alpha,
        &[query],
        proof.queried_values.clone(),
        LOG_DOMAIN,
    )?;
    let row: Vec<BaseField> = proof.queried_values[0].iter().map(|col| col[0]).collect();
    assert_eq!(
        row.as_slice(),
        polynomial_evaluations(domain)[query].to_m31_array()
    );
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
            "profile": PCS_PROFILE,
            "pcs_root": root.to_string(),
            "sampled_values": proof.sampled_values.clone().flatten_cols().into_iter().map(limbs).collect::<Vec<_>>(),
            "circle_root": proof.fri_proof.first_layer.commitment.to_string(),
            "line_root": inner.commitment.to_string(),
            "final_constant": limbs(last),
        },
        "native_proof": proof,
        "reference": {
            "config_digest": config_digest.to_string(),
            "root_digest": root_digest.to_string(),
            "prefix_digest": prefix_digest.to_string(),
            "query_digest": query_digest.to_string(),
            "sample_point": [limbs(sample_point.x), limbs(sample_point.y)],
            "quotient_alpha": limbs(alpha),
            "circle_alpha": limbs(circle_alpha),
            "line_alpha": limbs(line_alpha),
            "query": query,
            "row": row.into_iter().map(|v| v.0).collect::<Vec<_>>(),
            "fri_answer": limbs(answers[0]),
            "coefficients": (COEFFICIENTS.map(limbs)),
        },
    });
    println!("{}", serde_json::to_string_pretty(&fixture)?);
    Ok(())
}
