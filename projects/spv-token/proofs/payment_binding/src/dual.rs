//! Portable active Demo-70 lineage for two independently issued merge inputs.

use alloc::vec::Vec;
use serde::{Deserialize, Serialize};

use crate::{hash256, lineage::Coin, sha, Cursor, Outpoint, MAX_MONEY};

pub const MAX_DUAL_WIRE_BYTES: usize = 1_500_000;
const DOMAIN: &[u8] = b"4thGraph/demo70/dual-lineage-policy/v1\0";

#[derive(Serialize, Deserialize)]
pub struct DualPolicy {
    pub profile_sha256: [u8; 32],
    pub anchor: Outpoint,
    pub right_outputs: [[u8; 32]; 2],
    pub mint_outputs: [[u8; 32]; 2],
    pub token_code_sha256: [u8; 32],
    pub transfer_verifier_sha256: [u8; 32],
    pub merge_verifier_sha256: [u8; 32],
}

impl DualPolicy {
    pub fn digest(&self) -> [u8; 32] {
        sha(&[
            DOMAIN,
            &self.profile_sha256,
            &self.anchor.wire(),
            &self.right_outputs[0],
            &self.right_outputs[1],
            &self.mint_outputs[0],
            &self.mint_outputs[1],
            &self.token_code_sha256,
            &self.transfer_verifier_sha256,
            &self.merge_verifier_sha256,
        ]
        .concat())
    }
}

#[derive(Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct DualClaim {
    pub policy_sha256: [u8; 32],
    pub right_mask: u8,
    pub token_inputs: Vec<Outpoint>,
    pub outputs: Vec<Coin>,
}

#[derive(Serialize, Deserialize)]
pub struct DualJournal {
    pub image_id: [u8; 32],
    pub claim: DualClaim,
}

#[derive(Serialize, Deserialize)]
pub enum DualStep {
    Branch {
        right: u8,
        lengths: [u32; 4],
    },
    Merge {
        parents: [DualJournal; 2],
        length: u32,
    },
}

struct WireInput<'a> {
    outpoint: Outpoint,
    witness: &'a [u8],
}

struct WireOutput<'a> {
    encoded: &'a [u8],
    script: &'a [u8],
    satoshis: u64,
}

struct WireTx<'a> {
    txid: [u8; 32],
    inputs: Vec<WireInput<'a>>,
    outputs: Vec<WireOutput<'a>>,
}

impl<'a> WireTx<'a> {
    fn parse(raw: &'a [u8], input_count: usize) -> Result<Self, &'static str> {
        let mut cursor = Cursor {
            data: raw,
            offset: 0,
        };
        if raw.len() > MAX_DUAL_WIRE_BYTES
            || cursor.array::<4>()? != 2u32.to_le_bytes()
            || cursor.compact()? != input_count
        {
            return Err("unexpected Demo-70 transaction envelope");
        }
        let mut inputs = Vec::with_capacity(input_count);
        for _ in 0..input_count {
            let (outpoint, sequence, witness) = cursor.signed_input()?;
            if sequence != [0xff; 4]
                || inputs
                    .iter()
                    .any(|item: &WireInput| item.outpoint == outpoint)
            {
                return Err("expected distinct final-sequence inputs");
            }
            inputs.push(WireInput { outpoint, witness });
        }
        let count = cursor.compact()?;
        if !(1..=2).contains(&count) {
            return Err("expected one or two Demo-70 outputs");
        }
        let mut outputs = Vec::with_capacity(count);
        for _ in 0..count {
            let start = cursor.offset;
            let satoshis = u64::from_le_bytes(cursor.array()?);
            let size = cursor.compact()?;
            let script = cursor.take(size)?;
            if satoshis > MAX_MONEY {
                return Err("invalid Demo-70 output value");
            }
            outputs.push(WireOutput {
                encoded: &raw[start..cursor.offset],
                script,
                satoshis,
            });
        }
        if cursor.array::<4>()? != [0; 4] || cursor.offset != raw.len() {
            return Err("expected zero locktime and canonical transaction bytes");
        }
        Ok(Self {
            txid: hash256(raw),
            inputs,
            outputs,
        })
    }

    fn coins(&self, policy: &DualPolicy) -> Result<Vec<Coin>, &'static str> {
        self.outputs
            .iter()
            .enumerate()
            .map(|(vout, output)| {
                let script = output.script;
                if script.len() <= 36
                    || script[0] != 34
                    || !matches!(script[1], 2 | 3)
                    || script[35] != 0xab
                    || sha(&script[36..]) != policy.token_code_sha256
                    || !(1..=70).contains(&script[34])
                    || output.satoshis == 0
                {
                    return Err("expected an active output under the pinned Demo-70 Script");
                }
                Ok(Coin {
                    outpoint: Outpoint {
                        txid_wire: self.txid,
                        vout: vout as u32,
                    },
                    output_sha256: sha(output.encoded),
                    owner: script[1..34].to_vec(),
                    units: script[34],
                    frozen: false,
                    satoshis: output.satoshis,
                })
            })
            .collect()
    }
}

fn short_push<'a>(cursor: &mut Cursor<'a>) -> Result<&'a [u8], &'static str> {
    let size = cursor.take(1)?[0] as usize;
    if !(1..=75).contains(&size) {
        return Err("expected a short Demo-70 witness push");
    }
    cursor.take(size)
}

fn payment(
    policy: &DualPolicy,
    tx: &WireTx,
    parents: &[&Coin],
    token_fee: u64,
) -> Result<Vec<Coin>, &'static str> {
    let outputs = tx.coins(policy)?;
    let first = &outputs[0];
    let action = [&first.owner[..], &[first.units]].concat();
    for (input, parent) in tx.inputs.iter().zip(parents) {
        if input.outpoint != parent.outpoint || parent.frozen {
            return Err("transaction does not consume the exact ordered token parents");
        }
        let mut witness = Cursor {
            data: input.witness,
            offset: 0,
        };
        short_push(&mut witness)?;
        if short_push(&mut witness)? != policy.profile_sha256 || short_push(&mut witness)? != action
        {
            return Err("transaction witness does not bind the approved policy and payout");
        }
    }
    let total = parents
        .iter()
        .map(|coin| u16::from(coin.units))
        .sum::<u16>();
    if total > 70
        || total
            != outputs
                .iter()
                .map(|coin| u16::from(coin.units))
                .sum::<u16>()
        || parents.iter().map(|coin| coin.satoshis).sum::<u64>()
            != outputs.iter().map(|coin| coin.satoshis).sum::<u64>() + token_fee
        || outputs
            .get(1)
            .is_some_and(|change| change.owner != parents[0].owner || change.satoshis != 1200)
        || tx.inputs.last().unwrap().outpoint.vout != 0
    {
        return Err("token units, change or fee do not match the pinned Demo-70 transition");
    }
    Ok(outputs)
}

pub fn branch(
    policy: &DualPolicy,
    side: u8,
    [right_wire, mint_wire, split_wire, payment_wire]: [&[u8]; 4],
) -> Result<DualClaim, &'static str> {
    if side > 1 {
        return Err("expected a selected issuance right");
    }
    let right = WireTx::parse(right_wire, 1)?;
    if right.inputs[0].outpoint != policy.anchor
        || right.outputs.len() != 2
        || right
            .outputs
            .iter()
            .zip(policy.right_outputs)
            .any(|(output, expected)| sha(output.encoded) != expected)
    {
        return Err("rights differ from the two outputs of the approved issuance anchor");
    }
    let mint = WireTx::parse(mint_wire, 1)?;
    let consumed = Outpoint {
        txid_wire: right.txid,
        vout: u32::from(side),
    };
    if mint.inputs[0].outpoint != consumed
        || mint.outputs.len() != 1
        || sha(mint.outputs[0].encoded) != policy.mint_outputs[usize::from(side)]
    {
        return Err("mint does not consume the approved issuance right");
    }
    let minted = mint.coins(policy)?;
    if minted[0].units != if side == 0 { 30 } else { 40 } {
        return Err("unexpected quantity from the approved issuance right");
    }
    let split = WireTx::parse(split_wire, 2)?;
    let split_outputs = payment(policy, &split, &[&minted[0]], 100)?;
    let onward = WireTx::parse(payment_wire, 2)?;
    let outputs = payment(policy, &onward, &[&split_outputs[0]], 100)?;
    if split_outputs.len() != 2 || outputs.len() != 1 {
        return Err("branch requires a split followed by an independent no-change payment");
    }
    Ok(DualClaim {
        policy_sha256: policy.digest(),
        right_mask: 1u8 << side,
        token_inputs: alloc::vec![onward.inputs[0].outpoint.clone()],
        outputs,
    })
}

/// Both predecessor journals must already have been verified under one image.
pub fn merge(
    policy: &DualPolicy,
    parents: &[DualJournal; 2],
    raw: &[u8],
) -> Result<DualClaim, &'static str> {
    let policy_sha256 = policy.digest();
    let [left, right] = [&parents[0].claim, &parents[1].claim];
    if left.policy_sha256 != policy_sha256
        || right.policy_sha256 != policy_sha256
        || left.outputs.len() != 1
        || right.outputs.len() != 1
        || !matches!((left.right_mask, right.right_mask), (1, 2) | (2, 1))
        || left.outputs[0].outpoint == right.outputs[0].outpoint
    {
        return Err(
            "merge requires distinct independently issued parent receipts under one policy",
        );
    }
    let tx = WireTx::parse(raw, 3)?;
    let outputs = payment(policy, &tx, &[&left.outputs[0], &right.outputs[0]], 500)?;
    Ok(DualClaim {
        policy_sha256,
        right_mask: left.right_mask | right.right_mask,
        token_inputs: tx.inputs[..2]
            .iter()
            .map(|input| input.outpoint.clone())
            .collect(),
        outputs,
    })
}
