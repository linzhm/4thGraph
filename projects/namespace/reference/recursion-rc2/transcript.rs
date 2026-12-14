// Inserted by export_transcript.py after trusted preparation in a disposable copy.
{
    use p3_air::BaseAir;
    use p3_batch_stark::BatchShape;
    use p3_challenger::{CanObserve, FieldChallenger};
    use p3_field::{BasedVectorSpace, PrimeField64};
    use p3_lookup::logup::LogUpGadget;
    use p3_uni_stark::StarkGenericConfig;
    use rand::{RngExt, SeedableRng, distr::StandardUniform, rngs::Xoshiro256PlusPlus};
    let airs = vk.table_airs::<2>().unwrap();
    let public = vk.table_public_values(&ENDPOINT.map(F::from_u8)).unwrap();
    let common = vk.common_data();
    let pre = common.preprocessed.as_ref().unwrap();
    let shape = BatchShape {
        trace_widths: airs.iter().map(|air| BaseAir::<F>::width(air)).collect(),
        public_value_counts: public.iter().map(Vec::len).collect(),
        preprocessed_widths: pre.instances.iter().map(|v| v.as_ref().map_or(0, |x| x.width)).collect(),
        has_preprocessed_commitment: true,
        num_lookup_instances: common.lookups.iter().filter(|v| !v.is_empty()).count(),
        lookup_pow_bits: 0,
        has_randomization_commitment: false,
        ood_pow_bits: 0,
    };
    assert_eq!(public.concat(),ENDPOINT.map(F::from_u8));
    let mut c = vk.config().initialise_challenger();
    shape.domain_separator::<F, Ext>().seed(&mut c);
    let emit = |label:&str, data:&[F]|println!("rc2 {label} {:?}", data.iter().map(|v|v.as_canonical_u64()).collect::<Vec<_>>());
    struct Domain(Vec<F>);
    impl CanObserve<F> for Domain { fn observe(&mut self,x:F){self.0.push(x);} }
    let mut domain=Domain(vec![]);
    shape.domain_separator::<F,Ext>().seed(&mut domain);
    emit("domain",&domain.0);
    emit("seed",&c.sponge_state);
    emit("pending",&c.input_buffer);
    println!("rc2 widths {:?}",shape.trace_widths);
    println!("rc2 pre_widths {:?}",shape.preprocessed_widths);
    println!("rc2 degrees {:?}",vk.relation().trace_degree_bits());
    emit("pre",&pre.commitment.roots()[0]);
    let (_,challenges)=p3_recursion::replay_batch_stark_transcript(
        &airs,vk.config(),&proof.proof,&public,common,&LogUpGadget{}).unwrap();
    let words:Vec<F>=challenges.iter().flat_map(|x|x.as_basis_coefficients_slice().iter().copied()).collect();
    emit("challenges",&words);
    let mut rng=Xoshiro256PlusPlus::seed_from_u64(1);
    let a:[[F;8];4]=rng.sample(StandardUniform);
    let b:[[F;8];4]=rng.sample(StandardUniform);
    let partial:[F;22]=rng.sample(StandardUniform);
    emit("begin",&a.concat());
    emit("end",&b.concat());
    emit("partial",&partial);
    emit("diag",&p3_goldilocks::MATRIX_DIAG_8_GOLDILOCKS);
    for &d in vk.relation().trace_degree_bits(){c.observe_algebra_element(Ext::from(F::from_usize(d)));}
    c.observe(proof.proof.commitments.main.clone());
    c.observe_slice(&public.concat());
    c.observe(pre.commitment.clone());
    emit("before_lookup",&c.sponge_state);
    emit("before_pending",&c.input_buffer);
}
if std::env::var_os("V11_CHECK_OPENING").is_some() {
    let width = p3_lookup::check_bus_widths(&vk.common_data().lookups).unwrap();
    println!("ConstAir batch bus width {width}");
    let endpoint = ENDPOINT.map(F::from_u8);
    vk.verify(&proof, &endpoint).unwrap();
    let mut changed = raw.clone();
    changed[200] ^= 1;
    let bad: BatchStarkProof<Config> = bincode::deserialize(&changed).unwrap();
    assert_eq!(changed, bincode::serialize(&bad).unwrap());
    assert!(vk.verify(&bad, &endpoint).is_err());
    println!("Rust verified original and rejected opening byte 200");
}
