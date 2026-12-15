//! Bounded, canonical byte framing shared by the BTP and BEEF application profiles.

use crate::types::{Result, MAX_MONEY};
use sha2::{Digest, Sha256};

pub(crate) const MAX_TRANSACTION_BYTES: usize = 1_000_000;

pub(crate) struct Reader<'a> {
    raw: &'a [u8],
    cursor: usize,
}

impl<'a> Reader<'a> {
    pub(crate) fn new(raw: &'a [u8]) -> Self {
        Self { raw, cursor: 0 }
    }

    pub(crate) fn position(&self) -> usize {
        self.cursor
    }

    pub(crate) fn remaining(&self) -> &'a [u8] {
        &self.raw[self.cursor..]
    }

    pub(crate) fn take(&mut self, length: usize) -> Result<&'a [u8]> {
        if length > self.remaining().len() {
            return Err("truncated BSV wire bytes".into());
        }
        let start = self.cursor;
        self.cursor += length;
        Ok(&self.raw[start..self.cursor])
    }

    pub(crate) fn byte(&mut self) -> Result<u8> {
        Ok(self.take(1)?[0])
    }

    pub(crate) fn little_endian(&mut self, width: usize) -> Result<u64> {
        let mut word = [0; 8];
        word[..width].copy_from_slice(self.take(width)?);
        Ok(u64::from_le_bytes(word))
    }

    pub(crate) fn compact(&mut self) -> Result<u64> {
        let (width, minimum) = match self.byte()? {
            short @ 0..=252 => return Ok(u64::from(short)),
            253 => (2, 253),
            254 => (4, 65_536),
            255 => (8, 4_294_967_296),
        };
        let value = self.little_endian(width)?;
        if value < minimum {
            return Err("noncanonical CompactSize in BSV wire data".into());
        }
        Ok(value)
    }

    pub(crate) fn sized_bytes(&mut self) -> Result<&'a [u8]> {
        let length =
            usize::try_from(self.compact()?).map_err(|_| "BSV byte field exceeds bounds")?;
        self.take(length)
    }
}

pub(crate) fn compact_into(out: &mut Vec<u8>, value: u64) {
    match value {
        0..=252 => out.push(value as u8),
        253..=65_535 => {
            out.push(253);
            out.extend_from_slice(&(value as u16).to_le_bytes());
        }
        65_536..=4_294_967_295 => {
            out.push(254);
            out.extend_from_slice(&(value as u32).to_le_bytes());
        }
        _ => {
            out.push(255);
            out.extend_from_slice(&value.to_le_bytes());
        }
    }
}

pub(crate) fn hash256(raw: &[u8]) -> [u8; 32] {
    Sha256::digest(Sha256::digest(raw)).into()
}

/// Delimit one non-coinbase transaction in the confirmed-source profile.
pub(crate) fn confirmed_transaction<'a>(input: &mut Reader<'a>) -> Result<&'a [u8]> {
    parse_confirmed(input, |_| {})
}

pub(crate) fn output_values(raw: &[u8]) -> Result<Vec<u64>> {
    let mut reader = Reader::new(raw);
    let mut values = Vec::new();
    parse_confirmed(&mut reader, |amount| values.push(amount))?;
    if !reader.remaining().is_empty() {
        return Err("trailing transaction bytes".into());
    }
    Ok(values)
}

fn parse_confirmed<'a>(input: &mut Reader<'a>, mut output: impl FnMut(u64)) -> Result<&'a [u8]> {
    let start = input.cursor;
    input.take(4)?;
    let vin = input.compact()?;
    if vin == 0 || vin > (MAX_TRANSACTION_BYTES / 41) as u64 {
        return Err("invalid confirmed transaction input count".into());
    }
    for _ in 0..vin {
        let prevout = input.take(36)?;
        if prevout[..32] == [0; 32] && prevout[32..] == [0xff; 4] {
            return Err("coinbase is outside the confirmed source profile".into());
        }
        input.sized_bytes()?;
        input.take(4)?;
    }
    let vout = input.compact()?;
    if vout == 0 || vout > (MAX_TRANSACTION_BYTES / 9) as u64 {
        return Err("invalid confirmed transaction output count".into());
    }
    for _ in 0..vout {
        let amount = input.little_endian(8)?;
        if amount > MAX_MONEY {
            return Err("invalid confirmed transaction output amount".into());
        }
        input.sized_bytes()?;
        output(amount);
    }
    input.take(4)?;
    if input.cursor - start > MAX_TRANSACTION_BYTES {
        return Err("confirmed transaction exceeds its byte limit".into());
    }
    Ok(&input.raw[start..input.cursor])
}

#[cfg(test)]
mod tests {
    use super::*;

    fn transaction(satoshis: u64) -> Vec<u8> {
        let mut bytes = vec![2, 0, 0, 0, 1];
        bytes.extend_from_slice(&[3; 32]);
        bytes.extend_from_slice(&[0; 4]);
        bytes.extend_from_slice(&[1, 0x51]);
        bytes.extend_from_slice(&[0xff; 4]);
        bytes.push(1);
        bytes.extend_from_slice(&satoshis.to_le_bytes());
        bytes.extend_from_slice(&[1, 0x51, 0, 0, 0, 0]);
        bytes
    }

    #[test]
    fn exact_transaction_boundary_leaves_following_beef_reference() {
        let tx = transaction(546);
        let wire = [&tx[..], &[1, 0]].concat();
        let mut reader = Reader::new(&wire);
        assert_eq!(confirmed_transaction(&mut reader).unwrap(), tx);
        assert_eq!(reader.remaining(), &[1, 0]);
    }

    #[test]
    fn confirmed_profile_rejects_coinbase_amount_overflow_and_nonminimal_frame() {
        let mut coinbase = transaction(546);
        coinbase[5..37].fill(0);
        coinbase[37..41].fill(0xff);
        let raw = transaction(546);
        let nonminimal = [&raw[..4], &[253, 1, 0], &raw[5..]].concat();
        for invalid in [coinbase, transaction(MAX_MONEY + 1), nonminimal] {
            assert!(confirmed_transaction(&mut Reader::new(&invalid)).is_err());
        }
    }
}
