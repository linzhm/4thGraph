use p3_baby_bear::BabyBear as F;
use p3_field::PrimeCharacteristicRing;

pub const SEATS: usize = 6;
pub const ACTIONS: usize = 16;
pub const STATE: usize = 10;
pub const ROWS: usize = 32;
pub const BITS: usize = 25;
pub const MAX_CHIP: u64 = (1 << 24) - 1;
pub const START: usize = 15;
pub const MOVES: usize = START + STATE;
pub const END: usize = MOVES + 2 * ACTIONS;
pub const PLAN: usize = END + STATE;
pub const PLAN_SEATS: usize = PLAN + 4;
pub const POTS: usize = PLAN_SEATS + 3 * SEATS;
pub const OUTPOINT: usize = POTS + 3 * SEATS;
pub const PUBLIC: usize = OUTPOINT + 36;

pub fn cells(raw: &[u8]) -> Vec<u64> {
    raw.chunks_exact(8)
        .map(|cell| u64::from_le_bytes(cell.try_into().expect("eight bytes")))
        .collect()
}

/// Canonical integer decoding for the fixed public statement. The AIR checks
/// relations between these bounded values. A Script adapter must apply the same
/// decoding before observing them in a proof transcript.
pub fn decode(raw: &[u8]) -> Result<Vec<u64>, &'static str> {
    if raw.len() != 36 + OUTPOINT * 8 {
        return Err("wrong statement length");
    }
    let mut p = cells(&raw[36..]);
    if p.iter().any(|&v| v >= 1 << BITS) {
        return Err("public field out of range");
    }
    let count = p[0] as usize;
    let close = p[1];
    if !(1..=ACTIONS).contains(&count) || close > 1 || p[2] >= 6 || (close == 0 && count != ACTIONS)
    {
        return Err("invalid round header");
    }
    if p[3..15].iter().any(|&value| value > MAX_CHIP) || p[3..15].iter().sum::<u64>() >= 1 << BITS {
        return Err("invalid street caps or prior contributions");
    }
    if p[START] >= 6
        || p[START + 1] > MAX_CHIP
        || !(1..=MAX_CHIP).contains(&p[START + 2])
        || !(1..64).contains(&p[START + 3])
        || p[START + 3] & (1 << p[START]) == 0
        || p[END] > 6
        || (p[END + 3] == 0) != (close == 1)
    {
        return Err("invalid street boundary");
    }
    for seat in 0..SEATS {
        let wager = p[START + 4 + seat];
        let cap = p[3 + seat];
        let pending = (p[START + 3] >> seat) & 1 == 1;
        if wager > cap
            || wager > p[START + 1]
            || (pending && wager == cap)
            || (!pending && wager < cap && wager < p[START + 1])
        {
            return Err("invalid initial seat state");
        }
    }
    for (i, action) in p[MOVES..END].chunks_exact(2).enumerate() {
        if i < count {
            if action[0] >= 6 || action[1] > MAX_CHIP {
                return Err("invalid action record");
            }
        } else if action != [0, 0] {
            return Err("nonzero action padding");
        }
    }
    if close == 1 {
        if p[PLAN..PLAN + 3] != [6, p[2], 63] || p[PLAN + 3] > 6 {
            return Err("invalid close header");
        }
        for seat in 0..SEATS {
            let s = PLAN_SEATS + 3 * seat;
            if p[s] < p[9 + seat] || p[s + 1] > p[3 + seat] || p[s + 2] > MAX_CHIP {
                return Err("out-of-range close seat");
            }
        }
        let mut floor = 0;
        for (i, tier) in p[POTS..OUTPOINT].chunks_exact(3).enumerate() {
            let [cap, amount, mask] = tier.try_into().expect("three cells");
            if i < p[PLAN + 3] as usize {
                if cap <= floor || amount == 0 || mask > 63 || mask.count_ones() < 2 {
                    return Err("noncanonical pot tier");
                }
                floor = cap;
            } else if tier != [0, 0, 0] {
                return Err("nonzero pot padding");
            }
        }
    } else if p[PLAN..].iter().any(|&v| v != 0) {
        return Err("nonfinal segment supplied a close plan");
    }
    p.extend(raw[..36].iter().map(|&b| u64::from(b)));
    Ok(p)
}

pub fn fields(p: &[u64]) -> Vec<F> {
    p.iter().copied().map(F::from_u64).collect()
}
