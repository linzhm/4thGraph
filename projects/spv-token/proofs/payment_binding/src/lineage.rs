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
    pub frozen: bool,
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
    Transition { vout: u32, predecessor: Journal },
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

fn token_state<'a>(
    output: &Output<'a>,
    code: &[u8; 32],
) -> Result<(&'a [u8], u8, bool), &'static str> {
    let script = output.script;
    if script.len() <= 36
        || script[0] != 34
        || !matches!(script[1], 2 | 3)
        || script[35] != 0xab
        || !(1..=70).contains(&(script[34] & 0x7f))
        || sha(&script[36..]) != *code
        || output.satoshis == 0
        || output.satoshis > MAX_MONEY
    {
        return Err("expected an output under the pinned Demo-70 token Script");
    }
    Ok((&script[1..34], script[34] & 0x7f, script[34] & 0x80 != 0))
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
    let (holder, units, frozen) = token_state(&mint_output, &policy.token_code_sha256)?;
    if units != 30 || frozen {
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
            frozen,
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
pub fn renew(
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
    let (recipient, paid_units, paid_frozen) = token_state(&paid, &policy.token_code_sha256)?;
    let mut witness = Cursor {
        data: token_witness,
        offset: 0,
    };
    short_push(&mut witness)?;
    if short_push(&mut witness)? != policy.profile_sha256 {
        return Err("payment witness does not select the approved Demo-70 policy");
    }
    let action = short_push(&mut witness)?;
    let management = matches!(action, b"FZ" | b"UF");
    let (owner, units, value) = if management {
        let freezes = action == b"FZ";
        if count != 1
            || vout != 0
            || previous.coin.frozen == freezes
            || paid_frozen != freezes
            || recipient != previous.coin.owner
            || paid_units != previous.coin.units
            || paid.satoshis.checked_add(100) != Some(previous.coin.satoshis)
        {
            return Err(
                "management must toggle freeze state and preserve the holder and token units",
            );
        }
        (recipient, paid_units, paid.satoshis)
    } else {
        if previous.coin.frozen || paid_frozen || action != [&recipient[..], &[paid_units]].concat()
        {
            return Err("ordinary transfer requires active state and the exact output-zero action");
        }
        let (total_units, total_sats, selected) = if count == 2 {
            let change = read_output(&mut cursor)?;
            let (change_owner, change_units, change_frozen) =
                token_state(&change, &policy.token_code_sha256)?;
            if change_owner != previous.coin.owner || change_frozen || change.satoshis != 1200 {
                return Err(
                    "change must remain active with the previous holder and approved satoshis",
                );
            }
            let selected = if vout == 0 {
                (recipient, paid_units, paid.satoshis)
            } else {
                (change_owner, change_units, change.satoshis)
            };
            (
                u16::from(paid_units) + u16::from(change_units),
                paid.satoshis + change.satoshis,
                selected,
            )
        } else {
            (
                u16::from(paid_units),
                paid.satoshis,
                (recipient, paid_units, paid.satoshis),
            )
        };
        if total_units != u16::from(previous.coin.units)
            || total_sats.checked_add(100) != Some(previous.coin.satoshis)
        {
            return Err(
                "transfer does not preserve the token units or the fixed satoshi deduction",
            );
        }
        selected
    };
    Ok(Lineage {
        policy_sha256,
        coin: Coin {
            outpoint: binding.selected_output,
            output_sha256: binding.output_sha256,
            owner: owner.to_vec(),
            units,
            frozen: paid_frozen,
            satoshis: value,
        },
        transfer_count: previous
            .transfer_count
            .checked_add(u32::from(!management))
            .ok_or("lineage depth overflow")?,
        token_input: Some(binding.token_input),
        verifier_forkid_all: Some(binding.verifier_forkid_all),
    })
}
