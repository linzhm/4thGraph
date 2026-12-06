#![cfg_attr(target_os = "zkvm", no_std)]

extern crate alloc;

use alloc::vec::Vec;
use risc0_zkvm::sha::{Impl, Sha256};
use serde::{Deserialize, Serialize};

pub mod dual;
pub mod lineage;

// The managed profile has one token input and one proof-companion input.
// Limit the experiment to the current transaction shape and a bounded frame.
pub const MAX_WIRE_BYTES: usize = 1_000_000;
const MAX_MONEY: u64 = 2_100_000_000_000_000;

#[derive(Debug, Serialize, Deserialize)]
pub struct Parameters {
    pub policy_sha256: [u8; 32],
    pub vout: u32,
    pub verifier_satoshis: u64,
    pub verifier_script_code: Vec<u8>,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Outpoint {
    pub txid_wire: [u8; 32],
    pub vout: u32,
}

impl Outpoint {
    fn wire(&self) -> [u8; 36] {
        let mut bytes = [0; 36];
        bytes[..32].copy_from_slice(&self.txid_wire);
        bytes[32..].copy_from_slice(&self.vout.to_le_bytes());
        bytes
    }
}

#[derive(Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Claim {
    pub policy_sha256: [u8; 32],
    pub selected_output: Outpoint,
    pub output_sha256: [u8; 32],
    pub token_input: Outpoint,
    pub verifier_input: Outpoint,
    pub verifier_satoshis: u64,
    pub verifier_script_code_sha256: [u8; 32],
    pub verifier_forkid_all: [u8; 32],
}

struct Cursor<'a> {
    data: &'a [u8],
    offset: usize,
}

impl<'a> Cursor<'a> {
    fn take(&mut self, length: usize) -> Result<&'a [u8], &'static str> {
        let end = self
            .offset
            .checked_add(length)
            .ok_or("wire length overflow")?;
        let slice = self
            .data
            .get(self.offset..end)
            .ok_or("truncated transaction")?;
        self.offset = end;
        Ok(slice)
    }

    fn array<const N: usize>(&mut self) -> Result<[u8; N], &'static str> {
        Ok(self.take(N)?.try_into().unwrap())
    }

    fn compact(&mut self) -> Result<usize, &'static str> {
        let marker = self.take(1)?[0];
        let (value, minimum) = match marker {
            0..=252 => (u64::from(marker), 0),
            253 => (u64::from(u16::from_le_bytes(self.array()?)), 253),
            254 => (u64::from(u32::from_le_bytes(self.array()?)), 65536),
            255 => (u64::from_le_bytes(self.array()?), 1 << 32),
        };
        if value < minimum || value > MAX_WIRE_BYTES as u64 {
            return Err("noncanonical or unsupported CompactSize");
        }
        Ok(value as usize)
    }

    fn input(&mut self) -> Result<(Outpoint, [u8; 4]), &'static str> {
        let (outpoint, sequence, _) = self.signed_input()?;
        Ok((outpoint, sequence))
    }

    fn signed_input(&mut self) -> Result<(Outpoint, [u8; 4], &'a [u8]), &'static str> {
        let outpoint = Outpoint {
            txid_wire: self.array()?,
            vout: u32::from_le_bytes(self.array()?),
        };
        let script_len = self.compact()?;
        let script = self.take(script_len)?;
        Ok((outpoint, self.array()?, script))
    }
}

fn sha(data: &[u8]) -> [u8; 32] {
    Impl::hash_bytes(data).as_bytes().try_into().unwrap()
}

fn hash256(data: &[u8]) -> [u8; 32] {
    sha(&sha(data))
}

/// Bind the signed transaction's full wire txid and exact selected output to
/// the companion spend view. Chain inclusion and token ancestry are separate.
pub fn bind(raw: &[u8], parameters: &Parameters) -> Result<Claim, &'static str> {
    if raw.len() < 65
        || raw.len() > MAX_WIRE_BYTES
        || parameters.verifier_script_code.is_empty()
        || parameters.verifier_script_code.len() > 252
        || parameters.verifier_satoshis == 0
        || parameters.verifier_satoshis > MAX_MONEY
    {
        return Err("unsupported managed payment envelope or verifier parameters");
    }
    let mut cursor = Cursor {
        data: raw,
        offset: 0,
    };
    let version: [u8; 4] = cursor.array()?;
    if version != 2u32.to_le_bytes() || cursor.compact()? != 2 {
        return Err("expected a version-2 payment with two inputs");
    }
    let (token_input, token_sequence) = cursor.input()?;
    let (verifier_input, verifier_sequence) = cursor.input()?;
    if token_input == verifier_input || verifier_input.vout != 0 {
        return Err("expected distinct token and verifier funding outpoints");
    }
    let count = cursor.compact()?;
    if !(1..=2).contains(&count) || parameters.vout as usize >= count {
        return Err("selected output is outside the managed payment");
    }
    let outputs_start = cursor.offset;
    let mut selected = &raw[..0];
    for i in 0..count {
        let start = cursor.offset;
        if u64::from_le_bytes(cursor.array()?) > MAX_MONEY {
            return Err("invalid output amount");
        }
        let script_len = cursor.compact()?;
        cursor.take(script_len)?;
        if i == parameters.vout as usize {
            selected = &raw[start..cursor.offset];
        }
    }
    let outputs = &raw[outputs_start..cursor.offset];
    let locktime: [u8; 4] = cursor.array()?;
    if cursor.offset != raw.len() || locktime != [0; 4] {
        return Err("managed payment requires locktime zero and canonical wire bytes");
    }

    let prevouts = [token_input.wire(), verifier_input.wire()].concat();
    let sequences = [token_sequence, verifier_sequence].concat();
    let script_code = &parameters.verifier_script_code;
    let preimage = [
        version.as_slice(),
        &hash256(&prevouts),
        &hash256(&sequences),
        &verifier_input.wire(),
        &[script_code.len() as u8],
        script_code,
        &parameters.verifier_satoshis.to_le_bytes(),
        &verifier_sequence,
        &hash256(outputs),
        &locktime,
        &[0x41, 0, 0, 0],
    ]
    .concat();
    Ok(Claim {
        policy_sha256: parameters.policy_sha256,
        selected_output: Outpoint {
            txid_wire: hash256(raw),
            vout: parameters.vout,
        },
        output_sha256: sha(selected),
        token_input,
        verifier_input,
        verifier_satoshis: parameters.verifier_satoshis,
        verifier_script_code_sha256: sha(script_code),
        verifier_forkid_all: hash256(&preimage),
    })
}
