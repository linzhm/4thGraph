//! Pinned, local pair only. No untrusted proof ingestion or native CLAIM.
use super::*;
use p3_circuit::CircuitBuilder;
use p3_circuit::ops::GoldilocksD2Width8;
use p3_circuit::ops::{generate_poseidon2_trace, generate_recompose_trace};
use p3_recursion::pcs::{
    FriProofTargets, InputProofTargets, MerkleCapTargets, RecExtensionValMmcs, RecValMmcs, Witness,
    restore_fri_query_paths, set_fri_mmcs_private_data,
};
use p3_recursion::public_inputs::StarkVerifierInputsBuilder;
use p3_recursion::{
    FriVerifierParams, OpeningTranscript, Poseidon2Config, observe_opened_values,
    replay_uni_stark_transcript, verify_p3_uni_proof_circuit,
};
type M = RecValMmcs<F, 4, Hash, Compress>;
type Targets = FriProofTargets<
    F,
    Ext,
    RecExtensionValMmcs<F, Ext, 4, M>,
    InputProofTargets<F, Ext, M>,
    Witness<F>,
>;
type Inputs = StarkVerifierInputsBuilder<Config, MerkleCapTargets<F, 4>, Targets>;
#[test]
#[ignore = "requires fixed local rc2 proof pair"]
fn linked_circuit() {
    let file = path().with_extension("outer.bin");
    let verify_only = file.exists();
    let cfg = config(identity());
    let perm = fixed_goldilocks_poseidon2_8();
    let mut b = CircuitBuilder::<Ext>::new();
    b.enable_poseidon2_perm_width_8::<GoldilocksD2Width8, _>(
        generate_poseidon2_trace::<Ext, GoldilocksD2Width8>,
        perm.clone(),
    );
    b.enable_recompose::<F>(generate_recompose_trace::<F, Ext>);
    b.set_recompose_coeff_ctl_for_decompose_links(true);
    let pc = Poseidon2Config::GOLDILOCKS_D2_W8;
    let params = FriVerifierParams::with_mmcs(2, 0, 1, 0, 0, 64, pc);
    let tree = Tree::new(Hash::new(perm.clone()), Compress::new(perm), 0);
    let fri = FriParameters {
        log_blowup: 2,
        log_final_poly_len: 0,
        max_log_arity: 1,
        num_queries: 64,
        batch_proof_of_work_bits: 0,
        commit_proof_of_work_bits: 0,
        query_proof_of_work_bits: 0,
        mmcs: ExtensionMmcs::new(tree.clone()),
    };
    let mut public = vec![];
    let mut private = vec![];
    macro_rules! wire {
        ($air:expr,$bits:expr,$path:expr,$pis:expr) => {{
            let bytes = fs::read($path).unwrap();
            // Exact local shape templates only. The inner proofs are never
            // accepted as verification results by the outer verifier.
            let expected = match $bits {
                13 => "09c50a019816c9a0e0e479b0fe9d3d1c6cda77b9e45802c7eeea9f62cd0df332",
                11 => "40c17adbe113bf9b825d55813e2ed90c3aea4a092dd3cc2c5e4dce2b3fca098b",
                _ => unreachable!(),
            };
            assert_eq!(hex(&sha256(&bytes)), expected);
            let proof: Proof<Config> = bincode::deserialize(&bytes).unwrap();
            assert_eq!(proof.degree_bits, $bits);
            assert_eq!(bincode::serialize(&proof).unwrap(), bytes);
            let (_, vk) = setup_preprocessed(&cfg, &$air, $bits).unwrap().unwrap();
            let pis = $pis;
            let inputs = Inputs::allocate(&mut b, &proof, Some(&vk.commitment), pis.len());
            let caps = &inputs.preprocessed_commit.as_ref().unwrap().cap_targets;
            assert_eq!(caps.len(), 1);
            assert_eq!(vk.commitment.roots().len(), 1);
            for (&wire, &word) in caps[0].iter().zip(&vk.commitment.roots()[0]) {
                let c = b.define_const(Ext::from(word));
                let residual = b.sub(wire, c);
                b.assert_zero(residual);
            }
            let ids = verify_p3_uni_proof_circuit::<_, _, _, _, _, _, 8, 4>(
                &cfg,
                &$air,
                &mut b,
                &inputs.proof_targets,
                &inputs.air_public_targets,
                &inputs.preprocessed_commit,
                &params,
                pc,
            )
            .unwrap();
            println!("{} verifier {:?}", stringify!($air), b.construction_usage());
            let paths = if verify_only {
                None
            } else {
                let OpeningTranscript {
                    mut challenger,
                    commitments_with_opening_points,
                } = replay_uni_stark_transcript(&cfg, &$air, &proof, &pis, Some(&vk.commitment))
                    .unwrap();
                observe_opened_values::<Config>(
                    &mut challenger,
                    &commitments_with_opening_points,
                    0,
                );
                let claims: Vec<_> = commitments_with_opening_points
                    .into_iter()
                    .map(Into::into)
                    .collect();
                let paths = restore_fri_query_paths(
                    &fri,
                    &tree,
                    &tree,
                    &proof.opening_proof,
                    &mut challenger,
                    &claims,
                )
                .unwrap();
                let (a, d) = inputs.pack_values(&pis, &proof, &Some(vk.commitment));
                public.extend(a);
                private.extend(d);
                Some(paths)
            };
            (inputs.air_public_targets, ids, paths)
        }};
    }
    let (a, ai, ap) = wire!(sha::Archived, 13, base_path(), PRIOR.map(F::from_u8));
    let offset = public.len();
    let (s, si, sp) = wire!(Step, 11, path(), pair_values(ENDPOINT, PRIOR));
    assert_eq!((a.len(), s.len()), (191, 382));
    for i in 0..191 {
        let residual = b.sub(a[i], s[i + 191]);
        b.assert_zero(residual);
    }

    use p3_circuit::StatementExport;
    use p3_circuit_prover::batch_stark_prover::{
        poseidon2_air_builders_for_configs, poseidon2_preprocessor, recompose_air_builders,
        recompose_preprocessor,
    };
    use p3_circuit_prover::{
        BatchStarkProof, BatchStarkProver, ConstraintProfile, StatementAirBuilder,
        StatementPreprocessor, StatementProver, TablePacking,
    };
    let schema = b
        .set_statement_exports::<F>(
            &s[..191]
                .iter()
                .copied()
                .map(StatementExport::Base)
                .collect::<Vec<_>>(),
        )
        .unwrap();
    let circuit = b.build().unwrap();
    let run = |pi: &[Ext]| -> Result<_, String> {
        let mut r = circuit.runner();
        r.set_public_inputs(pi).map_err(|e| format!("{e:?}"))?;
        r.set_private_inputs(&private)
            .map_err(|e| format!("{e:?}"))?;
        for (ids, paths) in [(&ai, &ap), (&si, &sp)] {
            set_fri_mmcs_private_data::<F, Ext, 4>(&mut r, ids, paths.as_ref().unwrap(), pc)
                .map_err(|e| format!("{e:?}"))?;
        }
        r.run().map_err(|e| format!("{e:?}"))
    };
    let traces = if verify_only {
        None
    } else {
        let traces = run(&public).unwrap();
        public[offset + 191 + 115] += Ext::ONE;
        assert!(run(&public).is_err());
        println!("both verifier circuits executed and changed STEP input txid rejected");

        Some(traces)
    };
    let mut airs = poseidon2_air_builders_for_configs::<Config, 2>(vec![pc, pc.for_challenger()]);
    airs.extend(recompose_air_builders::<Config, 2>(1, true));
    airs.push(Box::new(StatementAirBuilder::<2>::new(schema.clone())));
    let mut prover = BatchStarkProver::new(config(identity()))
        .with_debug_lookups()
        .with_table_packing(TablePacking::new(4, 4).with_fri_params(0, 2));
    prover.register_poseidon2_table::<2>(pc);
    prover.register_poseidon2_table::<2>(pc.for_challenger());
    prover.register_recompose_table::<2>(true);
    prover.register_table_prover(Box::new(StatementProver::<2>::new(schema.clone())));
    let pre = [
        poseidon2_preprocessor::<F>(),
        recompose_preprocessor::<F>(true),
        Box::new(StatementPreprocessor::new(schema)),
    ];
    println!("preparing outer verifier");
    let prepared = prover
        .prepare_circuit::<Ext, 2>(&circuit, &pre, &airs, ConstraintProfile::Standard)
        .unwrap();
    let vk = prepared.verifier();
    println!("prepared {:?}", prepared.relation().trace_degree_bits());
    let raw = if verify_only {
        fs::read(&file).unwrap()
    } else {
        let proof = prepared.prove(traces.as_ref().unwrap()).unwrap();
        bincode::serialize(&proof).unwrap()
    };
    drop(prepared);
    let proof: BatchStarkProof<Config> = bincode::deserialize(&raw).unwrap();
    assert_eq!(raw, bincode::serialize(&proof).unwrap());
    vk.verify(&proof, &ENDPOINT.map(F::from_u8)).unwrap();
    let mut changed = *ENDPOINT;
    changed[115] ^= 1;
    assert!(vk.verify(&proof, &changed.map(F::from_u8)).is_err());
    if !verify_only {
        let mut out = fs::File::create_new(file).unwrap();
        out.write_all(&raw).unwrap();
        out.sync_all().unwrap();
    }
    println!(
        "outer verified {} bytes sha256 {} rejected wrong endpoint",
        raw.len(),
        hex(&sha256(&raw))
    );
}
