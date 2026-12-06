//! Recursively verify predecessor receipts while binding a new receipt to real transaction bytes.

use super::{
    p2pkh, sha256d, txid, validate_transition, Check, Coin, Cursor, Graph, Hash, Identity, Output,
    Point, Sha256, Tx, MAX_TX_BYTES, MAX_WITNESS_BYTES,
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

fn opened_parent_claim(graph: &Graph, parent: &Point, coin: &Coin) -> Check<Hash> {
    let state_len = graph.identity.state_len();
    let script_len = u16::try_from(state_len + 3 + graph.script_code.len()).unwrap();
    let mut wire = Vec::with_capacity(11 + usize::from(script_len));
    wire.extend_from_slice(&coin.value.to_le_bytes());
    wire.push(253);
    wire.extend_from_slice(&script_len.to_le_bytes());
    wire.extend_from_slice(&[0x4c, state_len as u8]);
    wire.extend_from_slice(graph.identity.0);
    wire.extend_from_slice(&coin.owner);
    if graph.identity.managed() {
        wire.push(u8::from(coin.frozen));
    }
    wire.push(0xab);
    wire.extend_from_slice(graph.script_code);
    let output = Output {
        value: coin.value,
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
    let identity = Identity::read(&mut r)?;
    let anchor = identity.anchor();
    let target: Point = r.array()?;
    let script_code = r.cut(32_768)?;
    if script_code.len() < 253 {
        return Err("wrong compiled ColorRoot covenant size");
    }
    identity.check_managed_code_size(script_code)?;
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
    let outputs = graph.colored_outputs(&tx.outputs)?;
    if !matches!((colored_in_count, outputs.len()), (1, 1 | 2) | (2, 1)) {
        return Err("unsupported renewed ColorRoot shape");
    }
    match &tx.outputs[outputs.len()..] {
        [] => (),
        [change] if change.value > 0 && p2pkh(change.script) => (),
        _ => return Err("invalid ordinary change output"),
    }

    // The current covenant enforces holder or manager authorization and the
    // sponsor and companion roles. Open each actual colored parent under its
    // previously proved claim before checking the state transition.
    let mut coins = Vec::with_capacity(colored_in_count);
    for input in &tx.inputs[..colored_in_count] {
        let [kind] = r.array()?;
        let value = u64::from_le_bytes(r.array()?);
        let owner = r.array()?;
        let frozen = identity.managed() && Coin::read_status(r.array::<1>()?[0])?;
        let coin = Coin { value, owner, frozen };
        let claim = opened_parent_claim(&graph, &input.point, &coin)?;
        match kind {
            0 => verify_predecessor(&base_id, &claim)?,
            1 => verify_predecessor(&renewal_id, &renewed_claim(hash, &renewal_id, &base_id, claim))?,
            _ => return Err("unsupported predecessor receipt type"),
        }
        coins.push(coin);
    }
    if !r.0.is_empty() {
        return Err("renewal has trailing data");
    }
    validate_transition(&coins, &outputs)?;
    Ok(renewed_claim(hash, &renewal_id, &base_id, current_claim))
}
