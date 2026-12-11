//! Opt-in, four-lane constraint evaluation for the experimental Metal prover.

use rayon::prelude::*;
use risc0_circuit_rv32im_sys::risc0_circuit_rv32im_cpu_poly_fp;
use risc0_zkp::{
    core::log2_ceil,
    field::{Elem as _, ExtElem as _, RootsOfUnity as _},
    INV_RATE,
};

use crate::zirgen::circuit::{ExtVal, Val};

const LANES: usize = 4;
const CHUNK_ROWS: usize = 1024;

pub(super) struct Evaluation<'a> {
    pub accum: &'a [Val],
    pub data: &'a [Val],
    pub global: &'a [Val],
    pub mix: &'a [Val],
    pub poly_mix: &'a [ExtVal],
}

#[repr(C)]
struct Inputs {
    accum: *const Val,
    data: *const Val,
    global: *const Val,
    mix: *const Val,
    poly_mix: *const ExtVal,
    inverse_vanishing: *const Val,
    domain: usize,
    global_size: usize,
    mix_size: usize,
    poly_mix_size: usize,
}

#[link(name = "poker_rv32_neon", kind = "static")]
unsafe extern "C" {
    fn poker_rv32im_eval_neon(
        input: *const Inputs,
        first_group: usize,
        group_count: usize,
        check: *const *mut Val,
    );
}

impl Evaluation<'_> {
    pub(super) fn evaluate(&self, check: &mut [Val], po2: usize, domain: usize, compare: bool) {
        assert_eq!(INV_RATE, LANES);
        assert_eq!(ExtVal::EXT_SIZE, 4);
        assert_eq!(check.len(), ExtVal::EXT_SIZE * domain);
        assert_eq!(domain % LANES, 0);
        if compare {
            eprintln!("poker-constraints mode=neon-parity domain={domain}");
        } else {
            eprintln!("poker-constraints mode=neon domain={domain}");
        }

        // On an expanded domain of size N*4, (3*omega^i)^N-1 depends only on i mod 4.
        let inverse_vanishing: [Val; LANES] =
            std::array::from_fn(|row| inverse_denominator(po2, row));
        let (c0, rest) = check.split_at_mut(domain);
        let (c1, rest) = rest.split_at_mut(domain);
        let (c2, c3) = rest.split_at_mut(domain);
        c0.par_chunks_mut(CHUNK_ROWS)
            .zip(c1.par_chunks_mut(CHUNK_ROWS))
            .zip(c2.par_chunks_mut(CHUNK_ROWS))
            .zip(c3.par_chunks_mut(CHUNK_ROWS))
            .enumerate()
            .for_each(|(chunk, (((c0, c1), c2), c3))| {
                let input = Inputs {
                    accum: self.accum.as_ptr(),
                    data: self.data.as_ptr(),
                    global: self.global.as_ptr(),
                    mix: self.mix.as_ptr(),
                    poly_mix: self.poly_mix.as_ptr(),
                    inverse_vanishing: inverse_vanishing.as_ptr(),
                    domain,
                    global_size: self.global.len(),
                    mix_size: self.mix.len(),
                    poly_mix_size: self.poly_mix.len(),
                };
                let outputs = [
                    c0.as_mut_ptr(),
                    c1.as_mut_ptr(),
                    c2.as_mut_ptr(),
                    c3.as_mut_ptr(),
                ];
                // SAFETY: Rayon gives each invocation four disjoint slices. The C++
                // evaluator reads the shared input and writes exactly c0.len() values
                // to each output without retaining pointers.
                unsafe {
                    poker_rv32im_eval_neon(
                        &input,
                        chunk * CHUNK_ROWS / LANES,
                        c0.len() / LANES,
                        outputs.as_ptr(),
                    )
                };
            });

        if compare {
            self.compare_scalar(check, po2, domain);
        }
    }

    fn compare_scalar(&self, check: &[Val], po2: usize, domain: usize) {
        (0..domain).into_par_iter().for_each(|row| {
            let args = [
                self.accum.as_ptr(),
                self.data.as_ptr(),
                self.global.as_ptr(),
                self.mix.as_ptr(),
            ];
            let mut total = ExtVal::ZERO;
            // SAFETY: this is the stock scalar kernel on exactly the same LDE and
            // transcript inputs, with a local result for each row.
            let error = unsafe {
                risc0_circuit_rv32im_cpu_poly_fp(
                    row,
                    domain,
                    self.poly_mix.as_ptr(),
                    args.as_ptr(),
                    &mut total,
                )
            };
            assert!(error.is_null(), "scalar constraint evaluation failed");
            let expected = total * inverse_denominator(po2, row);
            for (coefficient, value) in expected.elems().iter().enumerate() {
                assert_eq!(
                    check[coefficient * domain + row],
                    *value,
                    "NEON and scalar constraint results differ at row {row}, coefficient {coefficient}"
                );
            }
        });
        eprintln!("poker-parity all_coefficients_match={}", check.len());
    }
}

fn inverse_denominator(po2: usize, row: usize) -> Val {
    let root = Val::ROU_FWD[po2 + log2_ceil(INV_RATE)].pow(row);
    ((Val::new(3) * root).pow(1 << po2) - Val::new(1)).inv()
}
