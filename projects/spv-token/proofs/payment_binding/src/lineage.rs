use alloc::vec::Vec;
use serde::{Deserialize, Serialize};

use crate::{bind, hash256, sha, Cursor, Outpoint, Parameters, MAX_MONEY, MAX_WIRE_BYTES};

const POLICY_DOMAIN: &[u8] = b"4thGraph/demo70/lineage-policy/v1\0";

#[derive(Debug, Serialize, Deserialize)]
pub struct Policy {
    pub profile_sha256: [u8; 32],
    pub anchor: Outpoint,
    pub right_output_sha256: [u8; 32],
    pub mint_output_sha256: [u8; 32],
    pub token_code_sha256: [u8; 32],
    pub verifier_lock_sha256: [u8; 32],
    pub verifier_satoshis: u64,
    pub verifier_script_code: Vec<u8>,
}

impl Policy {
    pub fn digest(&self) -> [u8; 32] {
        sha(&[
            POLICY_DOMAIN,
            &self.profile_sha256,
            &self.anchor.wire(),
            &self.right_output_sha256,
            &self.mint_output_sha256,
            &self.token_code_sha256,
            &self.verifier_lock_sha256,
            &self.verifier_satoshis.to_le_bytes(),
            &sha(&self.verifier_script_code),
        ]
        .concat())
    }
}

#[derive(Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Coin {
    pub outpoint: Outpoint,
    pub output_sha256: [u8; 32],
    pub owner: Vec<u8>,
    pub units: u8,
    pub satoshis: u64,
}

#[derive(Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Lineage {
    pub policy_sha256: [u8; 32],
    pub coin: Coin,
    pub transfer_count: u32,
    pub token_input: Option<Outpoint>,
    pub verifier_forkid_all: Option<[u8; 32]>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct Journal {
    pub image_id: [u8; 32],
    pub lineage: Lineage,
}

#[derive(Serialize, Deserialize)]
pub enum Step {
    Issue,
    Transfer { vout: u32, predecessor: Journal },
}

struct Output<'a> {
    raw: &'a [u8],
    script: &'a [u8],
    satoshis: u64,
}

fn read_output<'a>(cursor: &mut Cursor<'a>) -> Result<Output<'a>, &'static str> {
    let start = cursor.offset;
    let satoshis = u64::from_le_bytes(cursor.array()?);
    let length = cursor.compact()?;
    let script = cursor.take(length)?;
    Ok(Output {
        raw: &cursor.data[start..cursor.offset],
        script,
        satoshis,
    })
}

fn active<'a>(output: &Output<'a>, code: &[u8; 32]) -> Result<(&'a [u8], u8), &'static str> {
    let script = output.script;
    if script.len() <= 36
        || script[0] != 34
        || !matches!(script[1], 2 | 3)
        || script[35] != 0xab
        || !(1..=70).contains(&script[34])
        || sha(&script[36..]) != *code
        || output.satoshis == 0
        || output.satoshis > MAX_MONEY
    {
        return Err("expected an active output under the pinned Demo-70 token Script");
    }
    Ok((&script[1..34], script[34]))
}

fn issuance_opening(raw: &[u8]) -> Result<(Outpoint, Output<'_>), &'static str> {
    let mut cursor = Cursor {
        data: raw,
        offset: 0,
    };
    if raw.len() > MAX_WIRE_BYTES
        || cursor.array::<4>()? != 2u32.to_le_bytes()
        || cursor.compact()? != 1
    {
        return Err("expected the native single-input issuance layout");
    }
    let (input, sequence) = cursor.input()?;
    if sequence != [255; 4] || cursor.compact()? != 1 {
        return Err("issuance requires one output and a final input sequence");
    }
    let output = read_output(&mut cursor)?;
    if cursor.array::<4>()? != [0; 4] || cursor.offset != raw.len() {
        return Err("issuance requires canonical signed wire bytes and locktime zero");
    }
    Ok((input, output))
}

pub fn issue(policy: &Policy, right: &[u8], mint: &[u8]) -> Result<Lineage, &'static str> {
    let (anchor, right_output) = issuance_opening(right)?;
    let (consumed_right, mint_output) = issuance_opening(mint)?;
    if anchor != policy.anchor
        || sha(right_output.raw) != policy.right_output_sha256
        || consumed_right
            != (Outpoint {
                txid_wire: hash256(right),
                vout: 0,
            })
        || sha(mint_output.raw) != policy.mint_output_sha256
    {
        return Err("mint does not descend from the exact approved issuance right and anchor");
    }
    let (holder, units) = active(&mint_output, &policy.token_code_sha256)?;
    if units != 30 {
        return Err("expected the approved 30-unit managed issuance");
    }
    Ok(Lineage {
        policy_sha256: policy.digest(),
        coin: Coin {
            outpoint: Outpoint {
                txid_wire: hash256(mint),
                vout: 0,
            },
            output_sha256: policy.mint_output_sha256,
            owner: holder.to_vec(),
            units,
            satoshis: mint_output.satoshis,
        },
        transfer_count: 0,
        token_input: None,
        verifier_forkid_all: None,
    })
}

fn short_push<'a>(cursor: &mut Cursor<'a>) -> Result<&'a [u8], &'static str> {
    let size = cursor.take(1)?[0] as usize;
    if size == 0 || size > 75 {
        return Err("expected a canonical short token witness push");
    }
    cursor.take(size)
}

/// Derive the next statement. The caller must verify the predecessor receipt
/// under the same image before treating this result as a verified lineage.
pub fn transfer(
    policy: &Policy,
    previous: &Lineage,
    raw: &[u8],
    vout: u32,
) -> Result<Lineage, &'static str> {
    let policy_sha256 = policy.digest();
    if previous.policy_sha256 != policy_sha256 {
        return Err("predecessor belongs to a different issuance policy");
    }
    let binding = bind(
        raw,
        &Parameters {
            policy_sha256: policy.profile_sha256,
            vout,
            verifier_satoshis: policy.verifier_satoshis,
            verifier_script_code: policy.verifier_script_code.clone(),
        },
    )?;
    if binding.token_input != previous.coin.outpoint {
        return Err("payment does not consume the exact certified token outpoint");
    }

    // bind checked the full wire shape. Read the token action and successor
    // states from that same serialization.
    let mut cursor = Cursor {
        data: raw,
        offset: 5,
    };
    let (_, _, token_witness) = cursor.signed_input()?;
    cursor.input()?;
    let count = cursor.compact()?;
    let paid = read_output(&mut cursor)?;
    let (recipient, paid_units) = active(&paid, &policy.token_code_sha256)?;
    let mut witness = Cursor {
        data: token_witness,
        offset: 0,
    };
    short_push(&mut witness)?;
    if short_push(&mut witness)? != policy.profile_sha256
        || short_push(&mut witness)? != [&recipient[..], &[paid_units]].concat()
    {
        return Err("expected the ordinary Demo-70 transfer action for output zero");
    }
    let (paid_and_change, sats, owner, units, value) = if count == 2 {
        let change = read_output(&mut cursor)?;
        let (change_owner, change_units) = active(&change, &policy.token_code_sha256)?;
        if change_owner != previous.coin.owner || change.satoshis != 1200 {
            return Err("change is not locked to the previous holder with the approved amount");
        }
        let (owner, units, value) = if vout == 0 {
            (recipient, paid_units, paid.satoshis)
        } else {
            (change_owner, change_units, change.satoshis)
        };
        (
            u16::from(paid_units) + u16::from(change_units),
            paid.satoshis + change.satoshis,
            owner,
            units,
            value,
        )
    } else {
        (
            u16::from(paid_units),
            paid.satoshis,
            recipient,
            paid_units,
            paid.satoshis,
        )
    };
    if paid_and_change != u16::from(previous.coin.units)
        || sats.checked_add(100) != Some(previous.coin.satoshis)
    {
        return Err("transfer does not preserve the token units or the fixed satoshi deduction");
    }
    Ok(Lineage {
        policy_sha256,
        coin: Coin {
            outpoint: binding.selected_output,
            output_sha256: binding.output_sha256,
            owner: owner.to_vec(),
            units,
            satoshis: value,
        },
        transfer_count: previous
            .transfer_count
            .checked_add(1)
            .ok_or("lineage depth overflow")?,
        token_input: Some(binding.token_input),
        verifier_forkid_all: Some(binding.verifier_forkid_all),
    })
}
