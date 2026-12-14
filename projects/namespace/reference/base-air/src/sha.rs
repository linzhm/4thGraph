//! One SHA compression per row. Fixed v11 parser gates share the compression input bytes.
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
pub(super) const CORE: usize = 64 + 32 + 256 + 16 * 32 + 48 * 34 + 64 * 70 + 8 * 33;
const SAVED: usize = CORE;
const PREV: usize = SAVED + 256;
const AUCTION: usize = PREV + 32;
const WIDTH: usize = AUCTION + 136;
const FIXED: usize = 139 + 3 * 4;
const START: usize = 131381;
const SETTLE: usize = 146617;
const OPEN: usize = 197207;
const FIELDS: [(usize, usize, usize); 3] = [
    (OPEN, 65835, 136),
    (OPEN, 65835 + 65573, 136),
    (SETTLE, 131395, 84),
];
// Witness generation. Store the full integer sum, including carry bits.
fn emit(row: &mut Vec<F>, sum: u64, n: usize) -> u32 {
    row.extend((0..n).map(|i| F::from_bool(sum >> i & 1 != 0)));
    sum as u32
}
pub(super) fn compress(row: &mut Vec<F>, chunk: &[u8], mut state: [u32; 8]) -> [u32; 8] {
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
    assert_eq!(row.len(), CORE);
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

// Every output data block is sandwiched between the two SETTLE
// compressions that contain its 11-byte prefix and 53-byte suffix.
#[derive(Clone, Copy)]
struct Block {
    offset: usize,
    len: usize,
    index: usize,
    second: bool,
}
fn schedule() -> Vec<Block> {
    let mut result = Vec::new();
    let mut offset = 0;
    for n in LENGTHS {
        for index in 0..blocks(n) {
            result.push(Block {
                offset,
                len: n,
                index,
                second: false,
            });
            if n == SETTLE && (START / 64..START / 64 + blocks(OUTPUT)).contains(&index) {
                result.push(Block {
                    offset: offset + START,
                    len: OUTPUT,
                    index: index - START / 64,
                    second: false,
                });
            }
        }
        result.push(Block {
            offset,
            len: n,
            index: 0,
            second: true,
        });
        offset += n;
    }
    assert_eq!(result.len(), HEIGHT);
    result
}
impl Block {
    fn fixed(self, rules: &[Option<u8>]) -> [F; FIXED] {
        let mut fixed = [F::ZERO; FIXED];
        let n = self.len;
        let r = self.index;
        let last = self.second || r + 1 == blocks(n);
        let out = n == OUTPUT;
        let paired =
            n == SETTLE && !self.second && (START / 64..START / 64 + blocks(OUTPUT)).contains(&r);
        fixed[0] = F::from_bool(last);
        fixed[1] = F::from_bool(last && !self.second && !out);
        fixed[130] = F::from_bool(paired || out);
        fixed[131] = F::from_bool(paired && r < START / 64 + OUTPUT / 64);
        fixed[132] = F::from_bool(out && !last);
        fixed[133] = F::from_bool(self.second);
        fixed[134] = F::from_bool(self.second && n == LENGTHS[0]);
        fixed[135] = F::from_bool(self.second && n == SETTLE);
        fixed[136] = F::from_bool(out && last);
        fixed[137] = F::from_bool(!self.second && !out && r == 0 && n != LENGTHS[0]);
        fixed[138] = F::from_bool(!self.second && n == SETTLE && r == 65672 / 64);
        for (i, (len, start, count)) in FIELDS.into_iter().enumerate() {
            // Include deployment and name beyond the 84 owner bytes.
            let span = if i == 2 { 168 } else { count };
            if !self.second && n == len && (start / 64..=(start + span - 1) / 64).contains(&r) {
                fixed[139 + 4 * i + r - start / 64] = F::ONE;
            }
        }
        let len = if self.second { 32 } else { n };
        let end = blocks(len) * 64;
        for j in 0..64 {
            let k = self.index * 64 + j;
            if k < len && !self.second {
                if let Some(value) = rules[self.offset + k] {
                    fixed[2 + j] = F::ONE;
                    fixed[66 + j] = F::from_u8(value);
                }
            } else if k >= len {
                fixed[2 + j] = F::ONE;
                fixed[66 + j] = F::from_u8(if k == len {
                    128
                } else if k >= end - 8 {
                    ((len as u64) * 8).to_be_bytes()[k + 8 - end]
                } else {
                    0
                });
            }
        }
        fixed
    }
}
struct Compression;
// Exact archive specialization. Supply all previously free bytes (including
// unlocking scripts and payout scripts) from verifier-owned preprocessing.
// This binds a vetted history, it does not execute arbitrary Script.
#[cfg(test)]
pub(crate) struct Archived;
#[cfg(test)]
impl BaseAir<F> for Archived {
    fn width(&self) -> usize {
        WIDTH
    }
    fn num_public_values(&self) -> usize {
        191
    }
    fn preprocessed_trace(&self) -> Option<p3_matrix::dense::RowMajorMatrix<F>> {
        let mut rules = framing();
        for (rule, byte) in rules.iter_mut().zip(base_archive()) {
            assert_eq!(*rule.get_or_insert(byte), byte);
        }
        Some(p3_matrix::dense::RowMajorMatrix::new(
            schedule()
                .into_iter()
                .flat_map(|v| v.fixed(&rules))
                .collect(),
            FIXED,
        ))
    }
}
#[cfg(test)]
impl<B: AirBuilder<F = F>> Air<B> for Archived {
    fn eval(&self, b: &mut B) {
        Compression.eval(b)
    }
}
#[cfg(test)]
pub(crate) fn archived_trace() -> p3_matrix::dense::RowMajorMatrix<F> {
    let mut values = Vec::with_capacity(WIDTH * HEIGHT);
    assert_eq!(
        replay(&base_archive(), CHECKPOINT, false, |r| values
            .extend_from_slice(r)),
        0
    );
    assert_eq!(values.len(), WIDTH * HEIGHT);
    p3_matrix::dense::RowMajorMatrix::new(values, WIDTH)
}
impl BaseAir<F> for Compression {
    fn width(&self) -> usize {
        WIDTH
    }
    fn num_public_values(&self) -> usize {
        191
    }
    fn preprocessed_trace(&self) -> Option<p3_matrix::dense::RowMajorMatrix<F>> {
        let rules = framing();
        Some(p3_matrix::dense::RowMajorMatrix::new(
            schedule()
                .into_iter()
                .flat_map(|v| v.fixed(&rules))
                .collect(),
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
        let state = compression(b, row, &fixed);
        let iv: [Word<B::Expr>; 8] =
            IV.map(|x| std::array::from_fn(|i| B::Expr::from_bool(x >> i & 1 != 0)));
        let reset: B::Expr = fixed[0].into();

        // On a lane switch the current result goes to the saved register
        // and the other chain resumes. The saved IV starts the output chain.
        let swap: B::Expr = fixed[130].into();
        for (i, (x, y)) in state.iter().flatten().zip(iv.iter().flatten()).enumerate() {
            let saved: B::Expr = row[SAVED + i].into();
            b.when_first_row().assert_eq(saved.clone(), y.clone());
            let result = x.clone() + reset.clone() * (y.clone() - x.clone());
            let diff = swap.clone() * (saved.clone() - result.clone());
            b.when_transition()
                .assert_eq(next[96 + i], result + diff.clone());
            b.when_transition().assert_eq(next[SAVED + i], saved - diff);
        }
        for j in 0..11 {
            b.when(fixed[131]).assert_eq(row[53 + j], next[j]);
        }
        for j in 0..53 {
            b.when(fixed[132]).assert_eq(row[11 + j], next[j]);
        }
        let public: [B::PublicVar; 191] = b.public_values().try_into().unwrap();
        for (start, bytes) in [
            (0, &CHECKPOINT[..83]),
            (147, &[0u8; 4][..]),
            (183, &52500u32.to_le_bytes()[..]),
            (187, &52500u32.to_le_bytes()[..]),
        ] {
            for (j, &v) in bytes.iter().enumerate() {
                b.when_first_row()
                    .assert_eq(public[start + j], B::Expr::from_u8(v));
            }
        }
        for j in 0..32 {
            let old: B::Expr = row[PREV + j].into();
            let digest: B::Expr = row[64 + j].into();
            let update: B::Expr = fixed[133].into();
            b.when_transition()
                .assert_eq(next[PREV + j], old.clone() + update * (digest - old));
            for (gate, pos) in [(134, 8), (135, 115), (136, 151)] {
                b.when(fixed[gate]).assert_eq(row[64 + j], public[pos + j]);
            }
            b.when(fixed[137]).assert_eq(row[5 + j], row[PREV + j]);
            b.when(fixed[138]).assert_eq(row[8 + j], row[PREV + j]);
            b.when_first_row()
                .assert_eq(row[AUCTION + j], public[83 + j]);
        }
        for j in 0..136 {
            b.when_transition()
                .assert_eq(row[AUCTION + j], next[AUCTION + j]);
        }
        for (i, (_, start, count)) in FIELDS.into_iter().enumerate() {
            for j in 0..count {
                let k = start % 64 + j;
                b.when(fixed[139 + 4 * i + k / 64])
                    .assert_eq(row[k % 64], row[AUCTION + j]);
            }
        }
        // NFT script begins at a block boundary. Select its second/third
        // blocks with the same fixed selectors as the owner bytes.
        for (start, pos, len) in [(87, 183, 4), (133, 44, 32), (165, 77, 6)] {
            for j in 0..len {
                let k = start + j;
                b.when(fixed[147 + k / 64])
                    .assert_eq(row[k % 64], public[pos + j]);
            }
        }
        for j in 0..32 {
            b.when(fixed[1]).assert_eq(row[64 + j], next[j]);
        }
    }
}
fn check(i: usize, fixed: &[[F; FIXED]], a: &[F], b: &[F], public: &[F]) -> usize {
    let last = i + 1 == HEIGHT;
    let mut builder = DebugConstraintBuilder::<F>::new(
        i,
        ViewPair::new(
            RowMajorMatrixView::new_row(a),
            RowMajorMatrixView::new_row(b),
        ),
        ViewPair::new(
            RowMajorMatrixView::new_row(&fixed[i]),
            RowMajorMatrixView::new_row(&fixed[(i + 1) % HEIGHT]),
        ),
        public,
        F::from_bool(i == 0),
        F::from_bool(last),
        F::from_bool(!last),
    );
    Compression.eval(&mut builder);
    builder.failures().len()
}
pub fn evaluate(raw: &[u8], statement: &[u8], controls: bool) -> usize {
    replay(raw, statement, controls, |_| {})
}
fn replay(raw: &[u8], statement: &[u8], controls: bool, mut collect: impl FnMut(&[F])) -> usize {
    let public = statement
        .iter()
        .copied()
        .map(F::from_u8)
        .collect::<Vec<_>>();
    let plan = schedule();
    let rules = framing();
    let fixed = plan.iter().map(|v| v.fixed(&rules)).collect::<Vec<_>>();
    let mut previous = Vec::with_capacity(WIDTH);
    let mut current = Vec::with_capacity(WIDTH);
    let mut state = IV;
    let mut saved = IV;
    let mut prev = [0u8; 32];
    let mut first = [0u8; 32];
    let auction = LENGTHS[..6].iter().sum::<usize>() + 65835;
    let mut bad = 0;
    for (i, &block) in plan.iter().enumerate() {
        let mut chunk = [0u8; 64];
        let start = block.index * 64;
        let len = if block.second { 32 } else { block.len };
        let count = 64.min(len.saturating_sub(start));
        if block.second {
            chunk[..32].copy_from_slice(&first);
        } else if count > 0 {
            chunk[..count].copy_from_slice(&raw[block.offset + start..][..count]);
        }
        if count < 64 && start <= len {
            chunk[count] = 128;
        }
        if block.index + 1 == blocks(len) {
            chunk[56..].copy_from_slice(&(len as u64 * 8).to_be_bytes());
        }
        state = compress(&mut current, &chunk, state);
        for word in saved {
            emit(&mut current, word as u64, 32);
        }
        current.extend(prev.map(F::from_u8));
        current.extend(raw[auction..auction + 136].iter().copied().map(F::from_u8));
        assert_eq!(current.len(), WIDTH);
        collect(&current);
        if fixed[i][0] == F::ONE {
            if block.len != OUTPUT {
                for (dst, x) in (if block.second { &mut prev } else { &mut first })
                    .iter_mut()
                    .zip(state.into_iter().flat_map(u32::to_be_bytes))
                {
                    *dst = x;
                }
            }
            state = IV;
        }
        if fixed[i][130] == F::ONE {
            std::mem::swap(&mut state, &mut saved);
        }
        if i > 0 {
            let errors = check(i - 1, &fixed, &previous, &current, &public);
            if errors > 0 && controls {
                println!("unexpected row {} failures {errors}", i - 1);
            }
            bad += errors;
            if controls {
                let test = |a: &[F], b: &[F]| assert!(check(i - 1, &fixed, a, b, &public) > 0);
                if i == 1 || i == blocks(LENGTHS[0]) || i == blocks(LENGTHS[0]) + 1 {
                    for j in [96, SAVED, PREV] {
                        current[j] += F::ONE;
                        test(&previous, &current);
                        current[j] -= F::ONE;
                    }
                    if block.second {
                        current[0] += F::ONE;
                        test(&previous, &current);
                        current[0] -= F::ONE;
                    }
                    if i == 1 {
                        previous[0] += F::ONE;
                        test(&previous, &current);
                        previous[0] -= F::ONE;
                    }
                    if i == blocks(LENGTHS[0]) + 1 {
                        let mut fake = [0u8; 64];
                        fake[..32]
                            .copy_from_slice(&Sha256.hash_iter(raw[..LENGTHS[0]].iter().copied()));
                        let mut row = Vec::new();
                        fake[62] = 1;
                        compress(&mut row, &fake, IV);
                        row.extend_from_slice(&previous[CORE..]);
                        test(&row, &current);
                    }
                }
                if block.len == OUTPUT && block.index == 0 {
                    current[10] += F::ONE;
                    test(&previous, &current);
                    current[10] -= F::ONE;
                }
                if plan[i - 1].len == OUTPUT && plan[i - 1].index == 0 {
                    current[52] += F::ONE;
                    test(&previous, &current);
                    current[52] -= F::ONE;
                }
                if plan[i - 1].len == SETTLE && plan[i - 1].index == 131392 / 64 {
                    // Change the parser's owner byte under unchanged SHA advice.
                    previous[35] += F::ONE;
                    // One digest decomposition and one auction-register equality.
                    assert_eq!(check(i - 1, &fixed, &previous, &current, &public), 2);
                    println!("rejected substituted NFT owner under unchanged SHA advice");
                    previous[35] -= F::ONE;
                }
            }
        }
        std::mem::swap(&mut current, &mut previous);
    }
    bad += check(HEIGHT - 1, &fixed, &previous, &previous, &public);
    if controls {
        println!("shared parser/SHA trace {HEIGHT} x {WIDTH} + {FIXED} fixed");
    }
    bad
}

pub(super) fn compression<B: AirBuilder<F = F>>(
    b: &mut B,
    row: &[B::Var],
    fixed: &[B::Var],
) -> [Word<B::Expr>; 8] {
    let mut advice = &row[96..CORE];
    let aux = &mut advice;
    let mut state: [Word<B::Expr>; 8] = std::array::from_fn(|_| read(b, aux, 32, None));
    let iv = IV.map(|x| std::array::from_fn::<_, 32, _>(|i| B::Expr::from_bool(x >> i & 1 != 0)));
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
        let ch: Word<B::Expr> =
            std::array::from_fn(|j| g[j].clone() + e[j].clone() * (f[j].clone() - g[j].clone()));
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
    for (j, x) in state
        .iter()
        .flat_map(|w| w.chunks_exact(8).rev().map(pack))
        .enumerate()
    {
        b.assert_eq(row[64 + j], x);
    }
    state
}
