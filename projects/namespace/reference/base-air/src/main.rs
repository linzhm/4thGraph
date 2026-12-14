//! v11 fixed-layout debug AIR. Compression binds the parser to raw SHA inputs.
mod sha;
use p3_air::{Air, AirBuilder, BaseAir, DebugConstraintBuilder, WindowAccess};
use p3_field::PrimeCharacteristicRing;
use p3_goldilocks::Goldilocks as F;
use p3_matrix::{dense::RowMajorMatrixView, stack::ViewPair};
use p3_sha256::Sha256;
use p3_symmetric::CryptographicHasher;
use std::io::{self, Read};

const LENGTHS: [usize; 8] = [2042, 6219, 6221, 6223, 6225, 137294, 197207, 146617];
const CHECKPOINT: &[u8; 191] = include_bytes!("../../fixtures/claim-v11/settle.bin");
const NAME: &[u8] = b"money.";
struct BaseEdges;
impl<T> BaseAir<T> for BaseEdges {
    fn width(&self) -> usize {
        LENGTHS.iter().sum::<usize>() + 9 * 32
    }
    fn num_public_values(&self) -> usize {
        191
    }
}

impl<AB: AirBuilder> Air<AB> for BaseEdges {
    fn eval(&self, b: &mut AB) {
        let main = b.main();
        let mut bytes = main.current_slice();
        let tx = LENGTHS.map(|n| {
            let (raw, rest) = bytes.split_at(n);
            bytes = rest;
            raw
        });
        let hash = |i: usize| &bytes[i * 32..i * 32 + 32];
        let public: [AB::PublicVar; 191] = b.public_values().try_into().unwrap();
        macro_rules! same {
            ($a:expr,$c:expr) => {{
                let a = &$a;
                let c = &$c;
                assert_eq!(a.len(), c.len());
                for (&x, &y) in a.iter().zip(c.iter()) {
                    b.assert_eq(x, y);
                }
            }};
        }
        macro_rules! fixed {
            ($a:expr,$c:expr) => {{
                let a = &$a;
                let c: &[u8] = &$c;
                assert_eq!(a.len(), c.len());
                for (&x, &y) in a.iter().zip(c.iter()) {
                    b.assert_eq(x, AB::Expr::from_u8(y));
                }
            }};
        }
        // Only identity/configuration is pinned. No winner, round, state or settlement txid pin.
        fixed!(public[..76], CHECKPOINT[..76]);
        fixed!(public[76..77], [6]);
        fixed!(public[77..83], NAME);
        same!(public[8..40], hash(0));
        same!(public[115..147], hash(7));
        fixed!(public[147..151], [0; 4]);
        same!(public[151..183], hash(8));
        for pos in [183, 187] {
            fixed!(public[pos..pos + 4], 52500u32.to_le_bytes());
        }

        // Canonical transaction framing for this exact layout, including CompactSize.
        for (i, raw) in tx.iter().enumerate() {
            fixed!(raw[..4], 2u32.to_le_bytes());
            let lens: &[usize] = match i {
                0 => &[0],
                1..=4 => &[2142, 0],
                5 => &[67676, 0],
                6 => &[65727, 0],
                _ => &[65622, 65622, 0],
            };
            fixed!(raw[4..5], [lens.len() as u8]);
            let mut p = 5;
            for (k, &n) in lens.iter().enumerate() {
                if i > 0 && (k == 0 || (i == 7 && k == 1)) {
                    same!(raw[p..p + 32], hash(i - 1));
                    let slot = if (2..=5).contains(&i) || k == 1 {
                        1u32
                    } else {
                        0
                    };
                    fixed!(raw[p + 32..p + 36], slot.to_le_bytes());
                }
                p += 36;
                if n == 0 {
                    fixed!(raw[p..p + 1], [0]);
                    p += 1;
                } else if n < 65536 {
                    fixed!(raw[p..p + 1], [253]);
                    fixed!(raw[p + 1..p + 3], (n as u16).to_le_bytes());
                    p += 3;
                } else {
                    fixed!(raw[p..p + 1], [254]);
                    fixed!(raw[p + 1..p + 5], (n as u32).to_le_bytes());
                    p += 5;
                }
                p += n;
                let seq = if i == 7 && k < 2 {
                    u32::MAX - 1
                } else {
                    u32::MAX
                };
                fixed!(raw[p..p + 4], seq.to_le_bytes());
                p += 4;
            }
            fixed!(raw[p..p + 1], [[1, 2, 2, 2, 2, 3, 9, 1][i]]);
            p += 1;
            macro_rules! output {
                ($amount:expr,$size:expr) => {{
                    let n: usize = $size;
                    fixed!(raw[p..p + 8], ($amount as u64).to_le_bytes());
                    p += 8;
                    if n < 253 {
                        fixed!(raw[p..p + 1], [n as u8]);
                        p += 1;
                    } else if n < 65536 {
                        fixed!(raw[p..p + 1], [253]);
                        fixed!(raw[p + 1..p + 3], (n as u16).to_le_bytes());
                        p += 3;
                    } else {
                        fixed!(raw[p..p + 1], [254]);
                        fixed!(raw[p + 1..p + 5], (n as u32).to_le_bytes());
                        p += 5;
                    }
                    let script = &raw[p..p + n];
                    p += n;
                    script
                }};
            }
            match i {
                0..=5 => {
                    if i == 5 {
                        let free = output!(22000, 65520);
                        fixed!(free[..3], [76, 97, 2]);
                        fixed!(free[3..99], [0; 96]);
                        same!(free[99..], tx[6][65832 + 139..65832 + 65560]);
                    }
                    for parent in (0..if i == 0 { 1 } else { 2 }).rev() {
                        let depth = i - parent;
                        let path = output!(3000, 1980 + depth);
                        fixed!(path[..1], [(37 + depth) as u8]);
                        let mut mask = [0; 37];
                        if parent == 1 {
                            mask[(NAME[depth] - b'a') as usize] = 1;
                        }
                        fixed!(path[1..38], mask);
                        fixed!(path[38..38 + depth], NAME[..depth]);
                        same!(path[38 + depth..], tx[0][96..2038]);
                    }
                }
                6 => {
                    let a = output!(21999, 65560);
                    let other = output!(1, 65560);
                    fixed!(a[..3], [76, 137, 0]);
                    fixed!(other[..3], [76, 137, 1]);
                    same!(a[3..], other[3..]);
                    same!(a[3..35], public[83..115]);
                    fixed!(a[87..95], 6400u64.to_le_bytes());
                    fixed!(a[95..99], 114u32.to_le_bytes());
                    for amount in [100, 100, 100, 100, 100, 100, 5800] {
                        let _ = output!(amount, 25);
                    }
                }
                _ => {
                    let nft = output!(22000, 15221);
                    fixed!(nft[..3], [76, 129, 3]);
                    same!(nft[3..87], tx[6][65832 + 3..65832 + 87]);
                    same!(nft[87..91], public[183..187]);
                    fixed!(nft[91..99], [0; 8]);
                    fixed!(nft[131..133], [171, 38]);
                    same!(nft[133..165], public[44..76]);
                    same!(nft[165..171], public[77..83]);
                }
            }
            assert_eq!(p + 4, raw.len());
            fixed!(raw[p..], (if i == 7 { 113u32 } else { 0 }).to_le_bytes());
        }
    }
}

fn failures(raw: &[u8], public: &[u8], rehash: bool, bind: bool) -> usize {
    let mut trace = raw.to_vec();
    let mut data = raw;
    for n in LENGTHS {
        let (item, rest) = data.split_at(n);
        data = rest;
        trace.extend(Sha256.hash_iter(Sha256.hash_iter(item.iter().copied())));
    }
    trace.extend(Sha256.hash_iter(raw[raw.len() - 15236..raw.len() - 4].iter().copied()));
    if !rehash {
        let begin = raw.len() + 7 * 32;
        trace[begin..begin + 32].copy_from_slice(&public[115..147]);
        trace[begin + 32..].copy_from_slice(&public[151..183]);
    }
    let fields = |v: &[u8]| v.iter().copied().map(F::from_u8).collect::<Vec<_>>();
    let row = fields(&trace);
    let inputs = fields(public);
    let view = RowMajorMatrixView::new_row(&row);
    let empty = RowMajorMatrixView::new(&[], 0);
    let mut builder = DebugConstraintBuilder::<F>::new(
        0,
        ViewPair::new(view, view),
        ViewPair::new(empty, empty),
        &inputs,
        F::ONE,
        F::ONE,
        F::ZERO,
    );
    BaseEdges.eval(&mut builder);
    builder.failures().len()
        + if bind {
            sha::evaluate(raw, &row, rehash)
        } else {
            0
        }
}

fn main() {
    let size = LENGTHS.iter().sum::<usize>();
    let mut raw = Vec::new();
    io::stdin()
        .take((size + 1) as u64)
        .read_to_end(&mut raw)
        .unwrap();
    assert_eq!(raw.len(), size);
    let start = std::time::Instant::now();
    let n = failures(&raw, CHECKPOINT, true, true);
    println!("positive with controls {:?}", start.elapsed());
    assert_eq!(n, 0, "archived projection");
    println!("Plonky3 debug AIR accepted {size} bytes, 191 public field elements");
    let last = size - LENGTHS[7];
    let mut wrong = *CHECKPOINT;
    wrong[147] = 1;
    assert!(failures(&raw, &wrong, true, false) > 0);
    for (label, at) in [
        ("first parent slot", LENGTHS[0] + 37),
        ("m mask", LENGTHS[0] + 2232 + 11 + 1 + 12),
        ("child character", LENGTHS[0] + 4223 + 11 + 38),
        ("same lock disconnected", last + 5),
        ("second auction slot", last + 65672 + 32),
        ("extra output count", last + 131380),
        ("changed winner", last + 131392 + 35),
        ("changed terminal", last + 131392 + 165),
    ] {
        raw[at] ^= 1;
        let mut changed = *CHECKPOINT;
        // Rebind endpoint and state to the modified bytes. Never rely on the original pin.
        changed[115..147]
            .copy_from_slice(&Sha256.hash_iter(Sha256.hash_iter(raw[last..].iter().copied())));
        changed[151..183]
            .copy_from_slice(&Sha256.hash_iter(raw[last + 131381..size - 4].iter().copied()));
        let bad = failures(&raw, &changed, true, false);
        assert!(bad > 0, "{label}");
        println!("rejected {label}: {bad}");
        raw[at] ^= 1;
    }
    // Keep the old public txid, rebuild all SHA advice for the changed unlocking bytes.
    // PUSHDATA4 of the ForkID preimage, flip hashPrevouts after nVersion.
    assert_eq!(&raw[last + 84..last + 93], &[0x4e, 43, 0, 1, 0, 2, 0, 0, 0]);
    raw[last + 93] ^= 1;
    assert!(failures(&raw, CHECKPOINT, true, false) > 0);
    assert_eq!(failures(&raw, CHECKPOINT, false, false), 0);
    let stale = failures(&raw, CHECKPOINT, false, true);
    assert!(stale > 0);
    println!("stale txid: parser alone accepts, SHA-bound AIR rejects ({stale} failures)");
    raw[last + 93] ^= 1;
    // Rebind the transaction ID but leave the serialized output digest stale.
    raw[size - 5] ^= 1;
    let mut endpoint = *CHECKPOINT;
    endpoint[115..147]
        .copy_from_slice(&Sha256.hash_iter(Sha256.hash_iter(raw[last..].iter().copied())));
    assert_eq!(failures(&raw, &endpoint, false, false), 0);
    let state = failures(&raw, &endpoint, false, true);
    assert!(state > 0);
    println!("stale TxOut digest with fresh txid rejected ({state} failures)");
}
