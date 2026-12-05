//! Recursively verify predecessor receipts while binding a new receipt to real transaction bytes.

use super::{
    check_identity_tag, p2pkh, sha256d, txid, Check, Cursor, Graph, Hash, Output, Point, Sha256,
    Tx, MAX_TX_BYTES, MAX_WITNESS_BYTES,
};
use std::collections::{BTreeMap, BTreeSet};

const WITNESS_DOMAIN: &[u8] = b"ColorRoot/renewal-witness/v1\0";
const CLAIM_DOMAIN: &[u8] = b"ColorRoot/renewed-lineage/v1\0";

fn renewed_claim(hash: Sha256, renewal_id: &Hash, base_id: &Hash, claim: Hash) -> Hash {
    let mut statement = CLAIM_DOMAIN.to_vec();
    statement.extend_from_slice(renewal_id);
    statement.extend_from_slice(base_id);
    statement.extend_from_slice(&claim);
    sha256d(hash, &statement)
}

fn opened_parent_claim(graph: &Graph, parent: &Point, value: u64, owner: &[u8; 33]) -> Check<Hash> {
    let script_len = u16::try_from(139 + graph.script_code.len()).unwrap();
    let mut wire = Vec::with_capacity(11 + usize::from(script_len));
    wire.extend_from_slice(&value.to_le_bytes());
    wire.push(253);
    wire.extend_from_slice(&script_len.to_le_bytes());
    wire.extend_from_slice(&[0x4c, 136]);
    wire.extend_from_slice(&graph.identity);
    wire.extend_from_slice(owner);
    wire.push(0xab);
    wire.extend_from_slice(graph.script_code);
    let output = Output {
        value,
        script: &wire[11..],
        script_field: &wire[8..],
        wire: &wire,
    };
    graph.claim(parent, &output)
}

/// Assumptions must be verified by the zkVM. Terminal consensus inclusion is
/// required by the wallet, which checks the adopted BSV chain separately.
pub fn prove_renewal(
    body: &[u8],
    hash: Sha256,
    mut verify_predecessor: impl FnMut(&Hash, &Hash) -> Check<()>,
) -> Check<Hash> {
    if body.len() > MAX_WITNESS_BYTES {
        return Err("renewal witness exceeds the ColorRoot proof profile");
    }
    let mut r = Cursor(body);
    if r.take(WITNESS_DOMAIN.len())? != WITNESS_DOMAIN {
        return Err("wrong renewal witness domain");
    }
    let renewal_id: Hash = r.array()?;
    let base_id: Hash = r.array()?;
    if renewal_id == base_id {
        return Err("renewal and base image IDs must differ");
    }
    let identity: [u8; 103] = r.array()?;
    check_identity_tag(&identity)?;
    let anchor: Point = identity[3..39].try_into().unwrap();
    let target: Point = r.array()?;
    let script_code = r.cut(32_768)?;
    if script_code.len() < 253 {
        return Err("wrong compiled ColorRoot covenant size");
    }
    let raw = r.cut(MAX_TX_BYTES)?;
    let mut txs = BTreeMap::new();
    let id = sha256d(hash, raw);
    if id != txid(&target) {
        return Err("renewal target does not match the actual transaction");
    }
    txs.insert(id, Tx::parse(raw)?);
    let graph = Graph {
        identity,
        anchor,
        script_code,
        txs,
        hash,
    };
    let (tx, chosen) = graph.get(&target)?;
    let mut inputs = BTreeSet::new();
    if tx.version != 2
        || tx.locktime != 0
        || !matches!(tx.inputs.len(), 3 | 4)
        || tx.inputs.iter().any(|input| {
            !input.signed || input.sequence != u32::MAX || !inputs.insert(input.point)
        })
        || inputs.contains(&anchor)
    {
        return Err("renewal requires distinct finalized transfer inputs");
    }
    let current_claim = graph.claim(&target, chosen)?;
    let colored_in_count = tx.inputs.len() - 2;
    graph.check_batch_companion(&tx.inputs[colored_in_count + 1].point)?;
    let mut colored_out_count = 0;
    let mut colored_out = 0;
    for output in &tx.outputs {
        if graph.holder(output).is_err() {
            break;
        }
        colored_out += output.value;
        colored_out_count += 1;
        if colored_out_count > 2 {
            return Err("renewal contains an extra ColorRoot output");
        }
    }
    if !matches!((colored_in_count, colored_out_count), (1, 1 | 2) | (2, 1)) {
        return Err("unsupported renewed ColorRoot shape");
    }
    match &tx.outputs[colored_out_count..] {
        [] => (),
        [change] if change.value > 0 && p2pkh(change.script) => (),
        _ => return Err("invalid ordinary change output"),
    }

    // The existing token covenant enforces holder authorization and the sponsor
    // and companion roles, using the actual previous outputs. Renewal verifies
    // every colored slot in that Covenant's input vector.
    let mut colored_in = 0;
    for input in &tx.inputs[..colored_in_count] {
        let [kind] = r.array()?;
        let value = u64::from_le_bytes(r.array()?);
        let owner = r.array()?;
        let claim = opened_parent_claim(&graph, &input.point, value, &owner)?;
        match kind {
            0 => verify_predecessor(&base_id, &claim)?,
            1 => verify_predecessor(&renewal_id, &renewed_claim(hash, &renewal_id, &base_id, claim))?,
            _ => return Err("unsupported predecessor receipt type"),
        }
        colored_in += value;
    }
    if !r.0.is_empty() || colored_in != colored_out {
        return Err("renewal does not conserve colored satoshis or has trailing data");
    }
    Ok(renewed_claim(hash, &renewal_id, &base_id, current_claim))
}
