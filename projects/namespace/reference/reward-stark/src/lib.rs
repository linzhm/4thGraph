//! Fixed-layout positive payout rows from a single synthetic BID.
pub const LIMIT: usize = 399;
pub const MAX_QUOTE: u64 = 2_100_000_000_000_000 - 22_000;

pub fn amount(bytes: &[u8]) -> u64 {
    u64::from_le_bytes(bytes[..8].try_into().unwrap())
}

/// Return the byte offset of the payment suffix after authenticating its arithmetic.
pub fn check(raw: &[u8]) -> usize {
    assert!((78..=16 + 62 * LIMIT).contains(&raw.len()));
    let total = amount(raw);
    let pot = amount(&raw[8..]);
    assert!((1..=17 * MAX_QUOTE).contains(&total));
    assert!((1..=MAX_QUOTE).contains(&pot));
    assert_eq!((raw.len() - 16) % 62, 0);
    let end = 16 + 28 * ((raw.len() - 16) / 62);
    let mut prefix = 0u64;
    let mut paid = 0u64;
    for (row, out) in raw[16..end]
        .chunks_exact(28)
        .zip(raw[end..].chunks_exact(34))
    {
        let weight = amount(&row[20..]);
        assert!((1..=MAX_QUOTE).contains(&weight));
        prefix = prefix.checked_add(weight).unwrap();
        assert!(prefix <= total);
        let reward = amount(out);
        assert!(reward > 0);
        paid = paid.checked_add(reward).unwrap();
        assert!(paid <= pot);
        // paid is floor(pot * prefix / total). Bounded products fit in u128.
        let scaled = pot as u128 * prefix as u128;
        let lower = total as u128 * paid as u128;
        assert!(lower <= scaled && scaled - lower < total as u128);
        assert_eq!(&out[8..12], &[0x19, 0x76, 0xa9, 0x14]);
        assert_eq!(&out[12..32], &row[..20]);
        assert_eq!(&out[32..], &[0x88, 0xac]);
    }
    assert_eq!((prefix, paid), (total, pot));
    end
}
