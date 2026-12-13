//! Recursively verify predecessor receipts while binding a new receipt to real transaction bytes.

use super::{
    p2pkh, sha256d, txid, validate_transition, Check, Coin, Cursor, Graph, Hash, Identity, Point,
    Sha256, Tx, KEY_SIZE, MANAGED_IDENTITY_SIZE, MAX_TX_BYTES, MAX_WITNESS_BYTES, SUPPLY,
};
use std::collections::{BTreeMap, BTreeSet};
use std::mem::size_of;

const WITNESS_DOMAIN: &[u8] = b"ColorRoot/renewal-witness/v1\0";
const CLAIM_DOMAIN: &[u8] = b"ColorRoot/renewed-lineage/v1\0";
const COMMON_PREFIX_BYTES: usize = WITNESS_DOMAIN.len() + 2 * size_of::<Hash>();
const MAX_PREFIX_BYTES: usize = COMMON_PREFIX_BYTES + MANAGED_IDENTITY_SIZE + size_of::<Point>();
const MAX_PARENT_BYTES: usize = 2 * (1 + size_of::<u64>() + KEY_SIZE + 1);
const MAX_CODE_BYTES: usize = 32_768;

struct RenewalHeader<'a> {
    renewal_id: Hash,
    base_id: Hash,
    identity: Identity<'a>,
    target: Point,
}

impl<'a> RenewalHeader<'a> {
    fn read(r: &mut Cursor<'a>) -> Check<Self> {
        if r.take(WITNESS_DOMAIN.len())? != WITNESS_DOMAIN {
            return Err("wrong renewal witness domain");
        }
        let renewal_id = r.array()?;
        let base_id = r.array()?;
        if renewal_id == base_id {
            return Err("renewal and base image IDs must differ");
        }
        let identity = Identity::read(r)?;
        let target = r.array()?;
        Ok(Self { renewal_id, base_id, identity, target })
    }
}

fn renewed_claim(hash: Sha256, renewal_id: &Hash, base_id: &Hash, claim: Hash) -> Hash {
    let mut statement = CLAIM_DOMAIN.to_vec();
    statement.extend_from_slice(renewal_id);
    statement.extend_from_slice(base_id);
    statement.extend_from_slice(&claim);
    sha256d(hash, &statement)
}

fn opened_parent_claim(graph: &Graph, parent: &Point, coin: Coin, code_digest: &Hash) -> Check<Hash> {
    if !(1..=SUPPLY).contains(&coin.value) || !matches!(coin.owner[0], 2 | 3) {
        return Err("output is not a canonical ColorRoot coin");
    }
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
    Ok(graph.coin_claim(parent, coin, &wire, code_digest))
}

/// Assumptions must be verified by the zkVM. Terminal consensus inclusion is
/// required by the wallet, which checks the adopted BSV chain separately.
pub fn prove_renewal(
    body: &[u8],
    hash: Sha256,
    verify_predecessor: impl FnMut(&Hash, &Hash) -> Check<()>,
) -> Check<Hash> {
    if body.len() > MAX_WITNESS_BYTES {
        return Err("renewal witness exceeds the ColorRoot proof profile");
    }
    let mut r = Cursor(body);
    let header = RenewalHeader::read(&mut r)?;
    let code = r.cut(MAX_CODE_BYTES)?;
    let raw = r.cut(MAX_TX_BYTES)?;
    prove_parts(header, code, raw, r.0, hash, verify_predecessor)
}

/// Read the large fields directly into word-aligned buffers. The zkVM SHA
/// implementation can hash full blocks there without copying the input.
/// `read` must fill the requested slice exactly or terminate execution.
pub fn prove_renewal_from_reader(
    size: usize,
    mut read: impl FnMut(&mut [u8]),
    hash: Sha256,
    verify_predecessor: impl FnMut(&Hash, &Hash) -> Check<()>,
) -> Check<Hash> {
    if size > MAX_WITNESS_BYTES {
        return Err("renewal witness exceeds the ColorRoot proof profile");
    }
    let mut remaining = size;
    let mut read_field = |remaining: &mut usize, field: &mut [u8]| {
        *remaining = remaining.checked_sub(field.len()).ok_or("truncated wire field")?;
        if !field.is_empty() {
            read(field);
        }
        Ok(())
    };
    let mut prefix = [0; MAX_PREFIX_BYTES];
    let tag_end = COMMON_PREFIX_BYTES + 3;
    read_field(&mut remaining, &mut prefix[..tag_end])?;
    let identity_size = Identity::size_for_tag(&prefix[COMMON_PREFIX_BYTES..tag_end])?;
    let end = COMMON_PREFIX_BYTES + identity_size + size_of::<Point>();
    read_field(&mut remaining, &mut prefix[tag_end..end])?;
    let header = RenewalHeader::read(&mut Cursor(&prefix[..end]))?;

    let mut read_large = |remaining: &mut usize, cap: usize| {
        let mut length = [0; 4];
        read_field(remaining, &mut length)?;
        let length = u32::from_le_bytes(length) as usize;
        if length > cap {
            return Err("length exceeds the ColorRoot proof profile");
        }
        if length > *remaining {
            return Err("truncated wire field");
        }
        let mut buffer = vec![0u8; length + 3];
        let start = buffer.as_ptr().align_offset(4);
        let field = &mut buffer[start..start + length];
        // The zkVM uses word I/O only when both address and length align.
        let (words, tail) = field.split_at_mut(length & !3);
        read_field(remaining, words)?;
        read_field(remaining, tail)?;
        Ok((buffer, start..start + length))
    };
    let (code, code_range) = read_large(&mut remaining, MAX_CODE_BYTES)?;
    let (raw, raw_range) = read_large(&mut remaining, MAX_TX_BYTES)?;
    let mut parents = [0; MAX_PARENT_BYTES];
    let parent_bytes = parents.get_mut(..remaining).ok_or("renewal has trailing data")?;
    if !parent_bytes.is_empty() {
        read(parent_bytes);
    }
    prove_parts(header, &code[code_range], &raw[raw_range], parent_bytes, hash, verify_predecessor)
}

fn prove_parts(
    header: RenewalHeader,
    script_code: &[u8],
    raw: &[u8],
    parents: &[u8],
    hash: Sha256,
    mut verify_predecessor: impl FnMut(&Hash, &Hash) -> Check<()>,
) -> Check<Hash> {
    let RenewalHeader { renewal_id, base_id, identity, target } = header;
    let anchor = identity.anchor();
    if script_code.len() < 253 {
        return Err("wrong compiled ColorRoot covenant size");
    }
    identity.check_managed_code_size(script_code)?;
    if sha256d(hash, raw) != txid(&target) {
        return Err("renewal target does not match the actual transaction");
    }
    let tx = Tx::parse(raw)?;
    let graph = Graph {
        identity,
        anchor,
        script_code,
        txs: BTreeMap::new(),
        hash,
    };
    let vout = u32::from_le_bytes(target[32..].try_into().unwrap()) as usize;
    let chosen = tx.outputs.get(vout).ok_or("ancestor output index out of range")?;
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
    let colored_in_count = tx.inputs.len() - 2;
    graph.check_batch_companion(&tx.inputs[colored_in_count + 1].point)?;
    let outputs = graph.colored_outputs(&tx.outputs)?;
    let selected = *outputs.get(vout).ok_or("output is not a canonical ColorRoot coin")?;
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
    let code_digest = hash(script_code);
    let current_claim = graph.coin_claim(&target, selected, chosen.wire, &code_digest);
    let mut r = Cursor(parents);
    let mut coins = Vec::with_capacity(colored_in_count);
    for input in &tx.inputs[..colored_in_count] {
        let [kind] = r.array()?;
        let value = u64::from_le_bytes(r.array()?);
        let owner = r.array()?;
        let frozen = identity.managed() && Coin::read_status(r.array::<1>()?[0])?;
        let coin = Coin { value, owner, frozen };
        let claim = opened_parent_claim(&graph, &input.point, coin, &code_digest)?;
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
