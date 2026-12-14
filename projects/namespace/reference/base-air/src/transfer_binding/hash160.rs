//! RIPEMD-160 of one constrained SHA-256 digest (one padded block).
use super::*;
use ark_r1cs_std::uint32::UInt32;
type W = UInt32<Fq>;
// Standard RIPEMD-160 message indices and rotation counts.
const STEPS: [(usize, usize); 160] = [
    (0, 11),
    (1, 14),
    (2, 15),
    (3, 12),
    (4, 5),
    (5, 8),
    (6, 7),
    (7, 9),
    (8, 11),
    (9, 13),
    (10, 14),
    (11, 15),
    (12, 6),
    (13, 7),
    (14, 9),
    (15, 8),
    (7, 7),
    (4, 6),
    (13, 8),
    (1, 13),
    (10, 11),
    (6, 9),
    (15, 7),
    (3, 15),
    (12, 7),
    (0, 12),
    (9, 15),
    (5, 9),
    (2, 11),
    (14, 7),
    (11, 13),
    (8, 12),
    (3, 11),
    (10, 13),
    (14, 6),
    (4, 7),
    (9, 14),
    (15, 9),
    (8, 13),
    (1, 15),
    (2, 14),
    (7, 8),
    (0, 13),
    (6, 6),
    (13, 5),
    (11, 12),
    (5, 7),
    (12, 5),
    (1, 11),
    (9, 12),
    (11, 14),
    (10, 15),
    (0, 14),
    (8, 15),
    (12, 9),
    (4, 8),
    (13, 9),
    (3, 14),
    (7, 5),
    (15, 6),
    (14, 8),
    (5, 6),
    (6, 5),
    (2, 12),
    (4, 9),
    (0, 15),
    (5, 5),
    (9, 11),
    (7, 6),
    (12, 8),
    (2, 13),
    (10, 12),
    (14, 5),
    (1, 12),
    (3, 13),
    (8, 14),
    (11, 11),
    (6, 8),
    (15, 5),
    (13, 6),
    (5, 8),
    (14, 9),
    (7, 9),
    (0, 11),
    (9, 13),
    (2, 15),
    (11, 15),
    (4, 5),
    (13, 7),
    (6, 7),
    (15, 8),
    (8, 11),
    (1, 14),
    (10, 14),
    (3, 12),
    (12, 6),
    (6, 9),
    (11, 13),
    (3, 15),
    (7, 7),
    (0, 12),
    (13, 8),
    (5, 9),
    (10, 11),
    (14, 7),
    (15, 7),
    (8, 12),
    (12, 7),
    (4, 6),
    (9, 15),
    (1, 13),
    (2, 11),
    (15, 9),
    (5, 7),
    (1, 15),
    (3, 11),
    (7, 8),
    (14, 6),
    (6, 6),
    (9, 14),
    (11, 12),
    (8, 13),
    (12, 5),
    (2, 14),
    (10, 13),
    (0, 13),
    (4, 7),
    (13, 5),
    (8, 15),
    (6, 5),
    (4, 8),
    (1, 11),
    (3, 14),
    (11, 14),
    (15, 6),
    (0, 14),
    (5, 6),
    (12, 9),
    (2, 12),
    (13, 9),
    (9, 12),
    (7, 5),
    (10, 15),
    (14, 8),
    (12, 8),
    (15, 5),
    (10, 12),
    (4, 9),
    (1, 12),
    (5, 5),
    (8, 14),
    (7, 6),
    (6, 8),
    (2, 13),
    (13, 6),
    (14, 5),
    (0, 15),
    (3, 13),
    (9, 11),
    (11, 11),
];
pub(super) fn owner(key: &[Byte]) -> Res<Vec<Byte>> {
    let mut data = Sha256Gadget::digest(key)?.0;
    data.push(Byte::constant(128));
    data.resize(64, Byte::constant(0));
    data[57] = Byte::constant(1); // little-endian bit length 256
    let words = data
        .chunks_exact(4)
        .map(W::from_bytes_le)
        .collect::<Res<Vec<_>>>()?;
    let iv = [0x67452301, 0xefcdab89, 0x98badcfe, 0x10325476, 0xc3d2e1f0].map(W::constant);
    let lane = |side: usize, constants: [u32; 5]| -> Res<[W; 5]> {
        let mut state = iv.clone();
        for i in 0..80 {
            let (j, k) = STEPS[80 * side + i];
            let [a, b, c, d, e] = state;
            let f = match if side == 0 { i / 16 } else { 4 - i / 16 } {
                0 => &b ^ &c ^ &d,
                1 => (&b & &c) | (!&b & &d),
                2 => (&b | !&c) ^ &d,
                3 => (&b & &d) | (&c & !&d),
                _ => &b ^ (&c | !&d),
            };
            let t =
                W::wrapping_add_many(&[a, f, words[j].clone(), W::constant(constants[i / 16])])?
                    .rotate_left(k)
                    .wrapping_add(&e);
            state = [e, t, b, c.rotate_left(10), d];
        }
        Ok(state)
    };
    let left = lane(0, [0, 0x5a827999, 0x6ed9eba1, 0x8f1bbcdc, 0xa953fd4e])?;
    let right = lane(1, [0x50a28be6, 0x5c4dd124, 0x6d703ef3, 0x7a6d76e9, 0])?;
    let mut out = Vec::new();
    for i in 0..5 {
        let x = W::wrapping_add_many(&[
            iv[(i + 1) % 5].clone(),
            left[(i + 2) % 5].clone(),
            right[(i + 3) % 5].clone(),
        ])?;
        out.extend(x.to_bytes_le()?);
    }
    Ok(out)
}
