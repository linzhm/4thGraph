//! One wide debug row, shared with the v11 parser. No lookup or cross-trace assumptions.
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
pub fn width() -> usize {
    (LENGTHS.map(|n| blocks(n) + 1).iter().sum::<usize>() + blocks(OUTPUT))
        * (16 * 32 + 48 * 34 + 64 * 70 + 8 * 33)
}

// Witness generation. Store the full integer sum, including carry bits.
fn emit(row: &mut Vec<F>, sum: u64, n: usize) -> u32 {
    row.extend((0..n).map(|i| F::from_bool(sum >> i & 1 != 0)));
    sum as u32
}
fn witness(row: &mut Vec<F>, msg: &[u8]) -> Vec<u8> {
    let mut padded = msg.to_vec();
    padded.push(128);
    padded.resize(blocks(msg.len()) * 64 - 8, 0);
    padded.extend((msg.len() as u64 * 8).to_be_bytes());
    let mut state = IV;
    for chunk in padded.chunks_exact(64) {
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
    }
    state.into_iter().flat_map(u32::to_be_bytes).collect()
}
pub fn extend(row: &mut Vec<F>, mut raw: &[u8]) {
    row.reserve_exact(width());
    for n in LENGTHS {
        let digest = witness(row, &raw[..n]);
        witness(row, &digest);
        if n == LENGTHS[7] {
            witness(row, &raw[n - 4 - OUTPUT..n - 4]);
        }
        raw = &raw[n..];
    }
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
fn digest<B: AirBuilder>(b: &mut B, aux: &mut &[B::Var], mut data: Vec<B::Expr>) -> Vec<B::Expr> {
    let len = data.len();
    data.push(B::Expr::from_u8(128));
    data.resize(blocks(len) * 64 - 8, B::Expr::ZERO);
    data.extend((len as u64 * 8).to_be_bytes().map(B::Expr::from_u8));
    let mut state: [Word<B::Expr>; 8] =
        IV.map(|x| std::array::from_fn(|i| B::Expr::from_bool(x >> i & 1 != 0)));
    for chunk in data.chunks_exact(64) {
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
    }
    state
        .iter()
        .flat_map(|word| word.chunks_exact(8).rev().map(pack))
        .collect()
}
pub struct BoundBase;
impl BaseAir<F> for BoundBase {
    fn width(&self) -> usize {
        <BaseEdges as BaseAir<F>>::width(&BaseEdges) + width()
    }
    fn num_public_values(&self) -> usize {
        191
    }
}
impl<B: AirBuilder<F = F>> Air<B> for BoundBase {
    fn eval(&self, b: &mut B) {
        BaseEdges.eval(b);
        let main = b.main();
        let (mut raw, rest) = main.current_slice().split_at(LENGTHS.iter().sum());
        let (hashes, mut aux) = rest.split_at(288);
        let fields = |bytes: &[B::Var]| bytes.iter().map(|&v| v.into()).collect();
        for (i, n) in LENGTHS.into_iter().enumerate() {
            let first = digest(b, &mut aux, fields(&raw[..n]));
            let txid = digest(b, &mut aux, first);
            for (v, &h) in txid.into_iter().zip(&hashes[i * 32..]) {
                b.assert_eq(v, h);
            }
            if i == 7 {
                let output = digest(b, &mut aux, fields(&raw[n - 4 - OUTPUT..n - 4]));
                for (v, &h) in output.into_iter().zip(&hashes[256..]) {
                    b.assert_eq(v, h);
                }
            }
            raw = &raw[n..];
        }
        assert!(aux.is_empty());
    }
}
