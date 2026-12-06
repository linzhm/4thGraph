//! Prove the exact onward payment, partial burn and terminal burn of a merge payout.

use alloc::vec::Vec;
use serde::{Deserialize, Serialize};

use super::{payment, short_push, DualJournal, DualPolicy, WireTx};
use crate::{lineage::Coin, sha, Cursor, Outpoint};

const BURN_DOMAIN: &[u8] = b"4thGraph/demo70/burn/v1\0";

#[derive(Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Refund {
    pub outpoint: Outpoint,
    pub output_sha256: [u8; 32],
    pub owner: Vec<u8>,
    pub satoshis: u64,
}

#[derive(Debug, PartialEq, Eq, Serialize, Deserialize)]
pub enum BurnSuccessor {
    Token(Coin),
    Refund(Refund),
}

#[derive(Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct BurnRecord {
    pub consumed: Outpoint,
    pub record: Outpoint,
    pub output_sha256: [u8; 32],
    pub units: u8,
    pub successor: BurnSuccessor,
}

#[derive(Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Continuation {
    pub policy_sha256: [u8; 32],
    pub merge_payout: Outpoint,
    pub onward: [Coin; 2],
    pub partial: BurnRecord,
    pub terminal: BurnRecord,
}

#[derive(Serialize, Deserialize)]
pub struct ContinuationJournal {
    pub image_id: [u8; 32],
    pub merge_image_id: [u8; 32],
    pub claim: Continuation,
}

fn burn(policy: &DualPolicy, parent: &Coin, raw: &[u8]) -> Result<BurnRecord, &'static str> {
    let tx = WireTx::parse(raw, 2)?;
    if tx.inputs[0].outpoint != parent.outpoint
        || parent.frozen
        || tx.inputs[1].outpoint.vout != 0
        || tx.outputs.len() != 2
    {
        return Err("burn must consume the exact active token and its proof companion");
    }
    let mut witness = Cursor {
        data: tx.inputs[0].witness,
        offset: 0,
    };
    short_push(&mut witness)?;
    if short_push(&mut witness)? != policy.profile_sha256 {
        return Err("burn witness selects a different policy");
    }
    let action = short_push(&mut witness)?;
    if action.len() != 1 || !(1..=parent.units).contains(&action[0]) {
        return Err("invalid burn amount");
    }
    let burned = action[0];
    let record = &tx.outputs[1];
    let expected_record = [
        &[0x00, 0x6a, (BURN_DOMAIN.len() + 33) as u8][..],
        BURN_DOMAIN,
        &policy.profile_sha256,
        &[burned],
    ]
    .concat();
    if record.satoshis != 0 || record.script != expected_record {
        return Err("burn record must commit the approved policy and exact burned units");
    }
    let payout = &tx.outputs[0];
    if payout.satoshis == 0 || payout.satoshis.checked_add(100) != Some(parent.satoshis) {
        return Err("burn payout does not preserve the token input value less the fixed fee");
    }
    let remaining = parent.units - burned;
    let successor = if remaining > 0 {
        let coin = tx.coin(policy, 0)?;
        if coin.units != remaining || coin.owner != parent.owner {
            return Err("partial burn must preserve the holder and exact remaining token units");
        }
        BurnSuccessor::Token(coin)
    } else {
        let script = [&[33][..], &parent.owner, &[0xac]].concat();
        if payout.script != script {
            return Err("terminal burn must produce the ordinary refund to the same holder");
        }
        BurnSuccessor::Refund(Refund {
            outpoint: Outpoint {
                txid_wire: tx.txid,
                vout: 0,
            },
            output_sha256: sha(payout.encoded),
            owner: parent.owner.clone(),
            satoshis: payout.satoshis,
        })
    };
    Ok(BurnRecord {
        consumed: parent.outpoint.clone(),
        record: Outpoint {
            txid_wire: tx.txid,
            vout: 1,
        },
        output_sha256: sha(record.encoded),
        units: burned,
        successor,
    })
}

/// The caller must verify the predecessor journal under the approved merge image.
pub fn continue_merge(
    policy: &DualPolicy,
    parent: &DualJournal,
    [onward_wire, partial_wire, terminal_wire]: [&[u8]; 3],
) -> Result<Continuation, &'static str> {
    let policy_sha256 = policy.digest();
    let merge = &parent.claim;
    if merge.policy_sha256 != policy_sha256
        || merge.right_mask != 3
        || merge.outputs.len() != 2
        || merge.outputs[0].outpoint.vout != 0
    {
        return Err("continuation needs the selected payout of the approved dual-issuance merge");
    }
    let merged = &merge.outputs[0];
    let tx = WireTx::parse(onward_wire, 2)?;
    let onward: [Coin; 2] = payment(policy, &tx, &[merged], 100)?
        .try_into()
        .map_err(|_| "expected the onward payment and token change")?;
    let partial = burn(policy, &onward[0], partial_wire)?;
    let BurnSuccessor::Token(survivor) = &partial.successor else {
        return Err("expected the token successor of a partial burn");
    };
    let terminal = burn(policy, survivor, terminal_wire)?;
    if !matches!(terminal.successor, BurnSuccessor::Refund(_)) {
        return Err("terminal burn must leave zero continuing units");
    }
    Ok(Continuation {
        policy_sha256,
        merge_payout: merged.outpoint.clone(),
        onward,
        partial,
        terminal,
    })
}
