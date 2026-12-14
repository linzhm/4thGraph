//! One SHA compression per row. Debug copy constraints connect the fixed parser.
use super::*;
use p3_sha256::H256_256 as IV;
// FIPS 180-4 constants from apps/charter/projects/groth16/circuits/sha256_bytes.circom.
const K: [u32; 64] = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
];
const OUTPUT: usize = 15232;
fn blocks(n: usize) -> usize {
    (n + 72) / 64
}
const HEIGHT: usize = 8192;
const WIDTH: usize = 64 + 32 + 256 + 16 * 32 + 48 * 34 + 64 * 70 + 8 * 33;
const FIXED: usize = 2 + 64 * 2;
// Witness generation. Store the full integer sum, including carry bits.
fn emit(row: &mut Vec<F>, sum: u64, n: usize) -> u32 {
    row.extend((0..n).map(|i| F::from_bool(sum >> i & 1 != 0)));
    sum as u32
}
fn compress(row: &mut Vec<F>, chunk: &[u8], mut state: [u32; 8]) -> [u32; 8] {
    row.clear();
    row.extend(chunk.iter().copied().map(F::from_u8));
    row.resize(96, F::ZERO);
    for x in state {
        emit(row, x as u64, 32);
    }
    let mut w = [0u32; 64];
    for (i, x) in chunk.chunks_exact(4).enumerate() {
        w[i] = emit(row, u32::from_be_bytes(x.try_into().unwrap()) as u64, 32);
    }
    for i in 16..64 {
        let x = w[i - 15];
        let y = w[i - 2];
        let s = x.rotate_right(7) ^ x.rotate_right(18) ^ (x >> 3);
        let t = y.rotate_right(17) ^ y.rotate_right(19) ^ (y >> 10);
        w[i] = emit(
            row,
            [s, t, w[i - 16], w[i - 7]].map(u64::from).iter().sum(),
            34,
        );
    }
    let start = state;
    for i in 0..64 {
        let [a, b, c, d, e, f, g, h] = state;
        let s = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
        let t = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
        let t1 = [h, s, g ^ (e & (f ^ g)), K[i], w[i]]
            .map(u64::from)
            .iter()
            .sum::<u64>();
        let t2 = t as u64 + ((a & b) ^ (a & c) ^ (b & c)) as u64;
        state = [
            emit(row, t1 + t2, 35),
            a,
            b,
            c,
            emit(row, t1 + d as u64, 35),
            e,
            f,
            g,
        ];
    }
    for j in 0..8 {
        state[j] = emit(row, start[j] as u64 + state[j] as u64, 33);
    }

    for (v, x) in row[64..96]
        .iter_mut()
        .zip(state.into_iter().flat_map(u32::to_be_bytes))
    {
        *v = F::from_u8(x);
    }
    assert_eq!(row.len(), WIDTH);
    state
}
type Word<E> = [E; 32];
fn pack<E: PrimeCharacteristicRing>(bits: &[E]) -> E {
    bits.iter()
        .rev()
        .fold(E::ZERO, |v, x| v.double() + x.clone())
}
fn xor<E: PrimeCharacteristicRing>(x: E, y: E) -> E {
    x.clone() + y.clone() - (x * y).double()
}
fn sigma<E: PrimeCharacteristicRing>(x: &Word<E>, a: usize, b: usize, c: usize, shift: bool) -> E {
    let bits: Word<E> = std::array::from_fn(|i| {
        let z = if shift && i + c >= 32 {
            E::ZERO
        } else {
            x[(i + c) % 32].clone()
        };
        xor(xor(x[(i + a) % 32].clone(), x[(i + b) % 32].clone()), z)
    });
    pack(&bits)
}
// All equalities are over Goldilocks. Both sides fit in 35 bits.
fn read<B: AirBuilder>(
    b: &mut B,
    aux: &mut &[B::Var],
    n: usize,
    sum: Option<B::Expr>,
) -> Word<B::Expr> {
    let (vars, rest) = aux.split_at(n);
    *aux = rest;
    for &v in vars {
        b.assert_bool(v);
    }
    let bits = vars.iter().map(|&v| v.into()).collect::<Vec<B::Expr>>();
    if let Some(s) = sum {
        b.assert_eq(pack(&bits), s);
    }
    std::array::from_fn(|i| bits[i].clone())
}

// Deterministic preprocessing uses lengths only. No transaction bytes or
// hash advice are part of the fixed columns.
#[derive(Clone, Copy)]
struct Block {
    offset: usize,
    len: usize,
    index: usize,
    second: bool,
    target: Option<usize>,
}
fn schedule() -> Vec<Block> {
    let mut result = Vec::new();
    let mut offset = 0;
    let size = LENGTHS.iter().sum::<usize>();
    for (i, n) in LENGTHS.into_iter().enumerate() {
        for index in 0..blocks(n) {
            result.push(Block {
                offset,
                len: n,
                index,
                second: false,
                target: None,
            });
        }
        result.push(Block {
            offset: 0,
            len: 32,
            index: 0,
            second: true,
            target: Some(size + i * 32),
        });
        offset += n;
    }
    for index in 0..blocks(OUTPUT) {
        result.push(Block {
            offset: size - 4 - OUTPUT,
            len: OUTPUT,
            index,
            second: false,
            target: (index + 1 == blocks(OUTPUT)).then_some(size + 256),
        });
    }
    assert_eq!(result.len(), HEIGHT);
    result
}
impl Block {
    fn fixed(self) -> [F; FIXED] {
        let mut fixed = [F::ZERO; FIXED];
        fixed[0] = F::from_bool(self.index + 1 == blocks(self.len)); // reset next IV
        fixed[1] = F::from_bool(fixed[0] == F::ONE && self.target.is_none()); // SHA256d bridge
        let end = blocks(self.len) * 64;
        for j in 0..64 {
            let k = self.index * 64 + j;
            if k >= self.len {
                fixed[2 + j] = F::ONE;
                fixed[66 + j] = F::from_u8(if k == self.len {
                    128
                } else if k >= end - 8 {
                    ((self.len as u64) * 8).to_be_bytes()[k + 8 - end]
                } else {
                    0
                });
            }
        }
        fixed
    }
}
struct Compression;
impl BaseAir<F> for Compression {
    fn width(&self) -> usize {
        WIDTH
    }
    fn preprocessed_trace(&self) -> Option<p3_matrix::dense::RowMajorMatrix<F>> {
        Some(p3_matrix::dense::RowMajorMatrix::new(
            schedule().into_iter().flat_map(Block::fixed).collect(),
            FIXED,
        ))
    }
}
impl<B: AirBuilder<F = F>> Air<B> for Compression {
    fn eval(&self, b: &mut B) {
        let main = b.main();
        let row = main.current_slice();
        let next = main.next_slice();
        let fixed = b.preprocessed().current_slice().to_vec();
        let mut advice = &row[96..];
        let aux = &mut advice;
        let mut state: [Word<B::Expr>; 8] = std::array::from_fn(|_| read(b, aux, 32, None));
        let iv =
            IV.map(|x| std::array::from_fn::<_, 32, _>(|i| B::Expr::from_bool(x >> i & 1 != 0)));
        for (x, y) in state.iter().flatten().zip(iv.iter().flatten()) {
            b.when_first_row().assert_eq(x.clone(), y.clone());
        }
        for j in 0..64 {
            b.when(fixed[2 + j]).assert_eq(row[j], fixed[66 + j]);
        }
        let chunk = row[..64]
            .iter()
            .copied()
            .map(Into::<B::Expr>::into)
            .collect::<Vec<_>>();
        let mut w = Vec::with_capacity(64);
        for bytes in chunk.chunks_exact(4) {
            let word = read(b, aux, 32, None);
            for (v, bits) in bytes.iter().zip(word.chunks_exact(8).rev()) {
                b.assert_eq(v.clone(), pack(bits));
            }
            w.push(word);
        }
        for i in 16..64 {
            let s = sigma(&w[i - 15], 7, 18, 3, true)
                + sigma(&w[i - 2], 17, 19, 10, true)
                + pack(&w[i - 16])
                + pack(&w[i - 7]);
            w.push(read(b, aux, 34, Some(s)));
        }
        let start = state.clone();
        for i in 0..64 {
            let [a, x, c, d, e, f, g, h] = state;
            let ch: Word<B::Expr> = std::array::from_fn(|j| {
                g[j].clone() + e[j].clone() * (f[j].clone() - g[j].clone())
            });
            let maj: Word<B::Expr> = std::array::from_fn(|j| {
                a[j].clone() * x[j].clone() + xor(a[j].clone(), x[j].clone()) * c[j].clone()
            });
            let t1 = pack(&h)
                + sigma(&e, 6, 11, 25, false)
                + pack(&ch)
                + B::Expr::from_u32(K[i])
                + pack(&w[i]);
            let t2 = sigma(&a, 2, 13, 22, false) + pack(&maj);
            state = [
                read(b, aux, 35, Some(t1.clone() + t2)),
                a,
                x,
                c,
                read(b, aux, 35, Some(t1 + pack(&d))),
                e,
                f,
                g,
            ];
        }
        for j in 0..8 {
            state[j] = read(b, aux, 33, Some(pack(&start[j]) + pack(&state[j])));
        }

        assert!(aux.is_empty());
        let reset: B::Expr = fixed[0].into();
        for ((x, y), &z) in state
            .iter()
            .flatten()
            .zip(iv.iter().flatten())
            .zip(&next[96..352])
        {
            b.when_transition()
                .assert_eq(z, x.clone() + reset.clone() * (y.clone() - x.clone()));
        }
        for (j, x) in state
            .iter()
            .flat_map(|w| w.chunks_exact(8).rev().map(pack))
            .enumerate()
        {
            b.assert_eq(row[64 + j], x);
            b.when(fixed[1]).assert_eq(row[64 + j], next[j]);
        }
    }
}
// In debug mode the other side of every copy gate is the very same parser
// row. A prover still needs a committed cross-table permutation argument.
fn link<B: AirBuilder<F = F>>(b: &mut B, block: Block, parser: &[B::Var]) {
    let main = b.main();
    let row = main.current_slice();
    if !block.second {
        let start = block.index * 64;
        for j in 0..64.min(block.len.saturating_sub(start)) {
            b.assert_eq(row[j], parser[block.offset + start + j]);
        }
    }
    if let Some(at) = block.target {
        for j in 0..32 {
            b.assert_eq(row[64 + j], parser[at + j]);
        }
    }
}

fn check(i: usize, plan: &[Block], a: &[F], b: &[F], parser: &[F]) -> usize {
    let last = i + 1 == HEIGHT;
    let fixed = plan[i].fixed();
    let successor = plan[(i + 1) % HEIGHT].fixed();
    let mut builder = DebugConstraintBuilder::<F>::new(
        i,
        ViewPair::new(
            RowMajorMatrixView::new_row(a),
            RowMajorMatrixView::new_row(b),
        ),
        ViewPair::new(
            RowMajorMatrixView::new_row(&fixed),
            RowMajorMatrixView::new_row(&successor),
        ),
        &[],
        F::from_bool(i == 0),
        F::from_bool(last),
        F::from_bool(!last),
    );
    Compression.eval(&mut builder);
    link(&mut builder, plan[i], parser);
    builder.failures().len()
}
pub fn evaluate(raw: &[u8], parser: &[F], controls: bool) -> usize {
    let plan = schedule();
    let mut previous = Vec::with_capacity(WIDTH);
    let mut current = Vec::with_capacity(WIDTH);
    let mut state = IV;
    let mut bad = 0;
    for (i, &block) in plan.iter().enumerate() {
        let mut chunk = [0u8; 64];
        let start = block.index * 64;
        let count = 64.min(block.len.saturating_sub(start));
        if block.second {
            chunk[..32].copy_from_slice(
                &state
                    .into_iter()
                    .flat_map(u32::to_be_bytes)
                    .collect::<Vec<_>>(),
            );
        } else if count > 0 {
            chunk[..count].copy_from_slice(&raw[block.offset + start..][..count]);
        }
        if count < 64 && start <= block.len {
            chunk[count] = 128;
        }
        if block.index + 1 == blocks(block.len) {
            chunk[56..].copy_from_slice(&(block.len as u64 * 8).to_be_bytes());
        }
        if block.index == 0 {
            state = IV;
        }
        state = compress(&mut current, &chunk, state);
        if i > 0 {
            bad += check(i - 1, &plan, &previous, &current, parser);
            if controls && (i == 1 || i == blocks(LENGTHS[0])) {
                // Only change next-row cells. No reevaluation of that row can mask
                // a missing transition constraint.
                for &j in if block.second {
                    &[0usize, 96][..]
                } else {
                    &[96][..]
                } {
                    current[j] = F::ONE - current[j];
                    assert!(check(i - 1, &plan, &previous, &current, parser) > 0);
                    current[j] = F::ONE - current[j];
                }
            }
            if controls && i == 1 {
                let mut altered = parser.to_vec();
                altered[0] += F::ONE;
                assert_eq!(check(0, &plan, &previous, &current, &altered), 1);
            }
            if controls && i == blocks(LENGTHS[0]) + 1 {
                // Recompute consistent advice for a second hash with broken padding.
                let mut fake = [0u8; 64];
                fake[..32].copy_from_slice(&Sha256.hash_iter(raw[..LENGTHS[0]].iter().copied()));
                fake[62] = 1;
                let mut row = Vec::new();
                compress(&mut row, &fake, IV);
                let mut copied = parser.to_vec();
                copied[raw.len()..raw.len() + 32].copy_from_slice(&row[64..96]);
                assert_eq!(check(i - 1, &plan, &row, &current, &copied), 1);
            }
        }
        std::mem::swap(&mut current, &mut previous);
    }
    bad += check(HEIGHT - 1, &plan, &previous, &previous, parser);
    if controls {
        println!(
            "SHA trace {HEIGHT} x {WIDTH} + {FIXED} fixed, rejected parser copy, state, IV reset, SHA256d bridge and padding mutations"
        );
    }
    bad
}
