//! Confirmed-source BEEF V1 against a caller-authenticated chain view.

use crate::bsv_wire::{
    compact_into, confirmed_transaction, hash256, Reader, MAX_TRANSACTION_BYTES,
};
use crate::types::Result;
use serde::{
    de::{Error, MapAccess, Visitor},
    Deserialize, Deserializer, Serialize,
};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt;

const VIEW_SCHEMA: &str = "yns.lease-selected-view/1";
const BEEF_V1: &[u8; 4] = b"\x01\x00\xbe\xef";
pub const MAX_BEEF_BYTES: usize = 32 * 1024 * 1024;
const MAX_EVENTS: usize = 4096;
const MAX_HEADERS: usize = 65_536;
const MAX_DEPTH: usize = 64;
type Digest = [u8; 32];

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct ViewCheckpoint {
    pub height: u32,
    pub block_hash: String,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct AcceptedView {
    pub schema: String,
    pub checkpoint: ViewCheckpoint,
    pub headers: Vec<String>,
    #[serde(deserialize_with = "deserialize_counts")]
    pub transaction_counts: BTreeMap<String, u32>,
    pub target: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct SourceEvent {
    pub transaction_hex: String,
    pub block_hash: String,
    pub position: u32,
    pub siblings: Vec<String>,
}

fn deserialize_counts<'de, D: Deserializer<'de>>(
    deserializer: D,
) -> std::result::Result<BTreeMap<String, u32>, D::Error> {
    struct CountVisitor;

    impl<'de> Visitor<'de> for CountVisitor {
        type Value = BTreeMap<String, u32>;

        fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            formatter.write_str("a bounded map of block hashes to authenticated transaction counts")
        }

        fn visit_map<M: MapAccess<'de>>(
            self,
            mut values: M,
        ) -> std::result::Result<Self::Value, M::Error> {
            let mut counts = BTreeMap::new();
            while let Some((hash, count)) = values.next_entry()? {
                if counts.len() >= MAX_HEADERS {
                    return Err(M::Error::custom("BEEF transaction counts exceed bounds"));
                }
                if counts.insert(hash, count).is_some() {
                    return Err(M::Error::custom(
                        "duplicate BEEF transaction count block hash",
                    ));
                }
            }
            Ok(counts)
        }
    }

    deserializer.deserialize_map(CountVisitor)
}

struct AcceptedBlock {
    hash: Digest,
    merkle_root: Digest,
    count: u32,
}

struct Branch {
    anchor_height: u32,
    blocks: Vec<AcceptedBlock>,
    heights: BTreeMap<Digest, u32>,
}

impl Branch {
    fn new(view: AcceptedView) -> Result<Self> {
        if view.schema != VIEW_SCHEMA
            || view.headers.len() > MAX_HEADERS
            || view.transaction_counts.len() != view.headers.len()
        {
            return Err("expected a bounded selected BEEF chain view".into());
        }
        let target = display_hash(&view.target)?;
        let mut parent = display_hash(&view.checkpoint.block_hash)?;
        let anchor_height = view.checkpoint.height;
        let mut heights = BTreeMap::new();
        let mut blocks = Vec::with_capacity(view.headers.len());
        let mut counts = BTreeMap::new();
        for (hash, count) in view.transaction_counts {
            if count == 0 {
                return Err("authenticated BEEF transaction counts must be positive".into());
            }
            counts.insert(display_hash(&hash)?, count);
        }

        for raw in view.headers {
            let header = canonical_hex(&raw, 80)?;
            if header.len() != 80 || header[4..36] != parent {
                return Err("BEEF headers do not connect to the caller's anchor".into());
            }
            let height = anchor_height
                .checked_add(blocks.len() as u32 + 1)
                .ok_or("BEEF header height exceeds bounds")?;
            let hash = hash256(&header);
            let count = *counts
                .get(&hash)
                .ok_or("missing independently authenticated BEEF transaction count")?;
            if heights.insert(hash, height).is_some() {
                return Err("duplicate BEEF header".into());
            }
            blocks.push(AcceptedBlock {
                hash,
                merkle_root: header[36..68].try_into().expect("checked header length"),
                count,
            });
            parent = hash;
        }
        if parent != target {
            return Err("BEEF header range does not match the selected target".into());
        }
        Ok(Self {
            anchor_height,
            blocks,
            heights,
        })
    }

    fn block(&self, height: u32) -> Result<&AcceptedBlock> {
        height
            .checked_sub(self.anchor_height)
            .and_then(|distance| distance.checked_sub(1))
            .and_then(|index| self.blocks.get(index as usize))
            .ok_or_else(|| "BEEF confirmation height is outside the selected branch".into())
    }

    fn height(&self, hash: Digest) -> Result<u32> {
        self.heights
            .get(&hash)
            .copied()
            .ok_or_else(|| "BEEF event block is outside the selected branch".into())
    }
}

fn canonical_hex(encoded: &str, maximum: usize) -> Result<Vec<u8>> {
    if encoded.len() > 2 * maximum
        || !encoded
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
    {
        return Err("BEEF hex bytes are not bounded canonical lowercase".into());
    }
    hex::decode(encoded).map_err(|_| "invalid BEEF hex bytes".into())
}

fn display_hash(encoded: &str) -> Result<Digest> {
    let mut bytes = [0; 32];
    hex::decode_to_slice(encoded, &mut bytes).map_err(|_| "invalid BEEF display hash")?;
    if encoded.bytes().any(|byte| byte.is_ascii_uppercase()) {
        return Err("BEEF display hash must be lowercase hexadecimal".into());
    }
    bytes.reverse();
    Ok(bytes)
}

fn displayed(mut hash: Digest) -> String {
    hash.reverse();
    hex::encode(hash)
}

fn expected_set(txids: Option<Vec<String>>) -> Result<Option<BTreeSet<Digest>>> {
    txids
        .map(|txids| {
            if txids.is_empty() || txids.len() > MAX_EVENTS {
                return Err("expected BEEF transaction IDs must be bounded and nonempty".into());
            }
            let mut ids = BTreeSet::new();
            for txid in txids {
                if !ids.insert(display_hash(&txid)?) {
                    return Err("duplicate expected BEEF transaction ID".into());
                }
            }
            Ok(ids)
        })
        .transpose()
}

fn check_expected(actual: &BTreeSet<Digest>, expected: Option<BTreeSet<Digest>>) -> Result<()> {
    if expected.is_some_and(|expected| &expected != actual) {
        return Err("BEEF transactions do not match the independently expected set".into());
    }
    Ok(())
}

fn event_index_bytes(value: usize) -> usize {
    if value < 253 {
        1
    } else {
        3
    } // event counts and indices are capped below 65,536
}

fn append_node(out: &mut Vec<u8>, position: u64, flags: u8, hash: Option<Digest>) {
    compact_into(out, position);
    out.push(flags);
    if let Some(hash) = hash {
        out.extend_from_slice(&hash);
    }
}

fn canonical_bump(
    height: u32,
    block: &AcceptedBlock,
    transaction: Digest,
    position: u32,
    siblings: &[Digest],
) -> Result<Vec<u8>> {
    if position >= block.count || siblings.len() > MAX_DEPTH {
        return Err("invalid BEEF transaction position or path depth".into());
    }
    let mut output = Vec::new();
    compact_into(&mut output, u64::from(height));
    let depth = (u32::BITS - (block.count - 1).leading_zeros()).max(1);
    output.push(depth as u8);
    let mut remaining = siblings.iter().copied();
    let mut current = transaction;
    let mut offset = u64::from(position);
    let mut width = u64::from(block.count);

    for level in 0..depth {
        if width == 1 {
            compact_into(&mut output, 1);
            append_node(&mut output, offset, 2, Some(transaction));
            break;
        }
        compact_into(&mut output, if level == 0 { 2 } else { 1 });
        let sibling_offset = offset ^ 1;
        let sibling = if sibling_offset == width {
            None
        } else {
            let sibling = remaining.next().ok_or("incomplete BEEF inclusion path")?;
            if sibling == current {
                return Err("ambiguous explicit duplicate in BEEF inclusion path".into());
            }
            Some(sibling)
        };
        if level == 0 && offset < sibling_offset {
            append_node(&mut output, offset, 2, Some(transaction));
        }
        append_node(
            &mut output,
            sibling_offset,
            u8::from(sibling.is_none()),
            sibling,
        );
        if level == 0 && sibling_offset < offset {
            append_node(&mut output, offset, 2, Some(transaction));
        }
        let sibling = sibling.unwrap_or(current);
        let (left, right) = if offset & 1 == 0 {
            (current, sibling)
        } else {
            (sibling, current)
        };
        let mut pair = [0; 64];
        pair[..32].copy_from_slice(&left);
        pair[32..].copy_from_slice(&right);
        current = hash256(&pair);
        offset /= 2;
        width = width.div_ceil(2);
    }
    if remaining.next().is_some() || current != block.merkle_root {
        return Err("BEEF inclusion path does not match the accepted header".into());
    }
    Ok(output)
}

struct Bump<'a> {
    height: u32,
    position: u32,
    transaction: Digest,
    siblings: Vec<Digest>,
    encoded: &'a [u8],
}

fn read_bump<'a>(reader: &mut Reader<'a>, raw: &'a [u8]) -> Result<Bump<'a>> {
    let start = reader.position();
    let height = u32::try_from(reader.compact()?).map_err(|_| "BEEF height exceeds bounds")?;
    let depth = usize::from(reader.byte()?);
    if !(1..=MAX_DEPTH).contains(&depth) {
        return Err("invalid BEEF BUMP depth".into());
    }
    let mut siblings = Vec::with_capacity(depth);
    let mut anchor = None;
    for level in 0..depth {
        let nodes = reader.compact()?;
        if nodes == 0 || nodes > if level == 0 { 2 } else { 1 } {
            return Err("invalid single-transaction BEEF BUMP level".into());
        }
        for _ in 0..nodes {
            let offset = reader.compact()?;
            match reader.byte()? {
                0 => siblings.push(
                    reader
                        .take(32)?
                        .try_into()
                        .expect("checked BEEF hash length"),
                ),
                1 => {}
                2 if level == 0 && anchor.is_none() => {
                    let position =
                        u32::try_from(offset).map_err(|_| "BEEF position exceeds bounds")?;
                    let hash = reader
                        .take(32)?
                        .try_into()
                        .expect("checked BEEF anchor length");
                    anchor = Some((position, hash));
                }
                _ => return Err("invalid BEEF BUMP flags".into()),
            }
        }
    }
    let (position, transaction) = anchor.ok_or("missing BEEF BUMP transaction anchor")?;
    Ok(Bump {
        height,
        position,
        transaction,
        siblings,
        encoded: &raw[start..reader.position()],
    })
}

/// Export canonical BEEF V1 for inclusions verified on the caller's accepted branch.
pub fn export(
    view: AcceptedView,
    events: Vec<SourceEvent>,
    expected_txids: Option<Vec<String>>,
) -> Result<Vec<u8>> {
    if events.is_empty() || events.len() > MAX_EVENTS {
        return Err("expected bounded nonempty BEEF source events".into());
    }
    let branch = Branch::new(view)?;
    let expected = expected_set(expected_txids)?;
    let mut exact_ids = BTreeSet::new();
    let mut ordered = BTreeMap::new();
    let mut bytes = BEEF_V1.len() + 2 * event_index_bytes(events.len());
    for event in events {
        let height = branch.height(display_hash(&event.block_hash)?)?;
        let block = branch.block(height)?;
        let raw = canonical_hex(&event.transaction_hex, MAX_TRANSACTION_BYTES)?;
        let mut reader = Reader::new(&raw);
        let transaction = hash256(confirmed_transaction(&mut reader)?);
        if !reader.remaining().is_empty() || !exact_ids.insert(transaction) {
            return Err("trailing or duplicated BEEF source transaction".into());
        }
        if event.siblings.len() > MAX_DEPTH {
            return Err("BEEF inclusion siblings exceed bounds".into());
        }
        let siblings: Vec<_> = event
            .siblings
            .iter()
            .map(|value| display_hash(value))
            .collect::<Result<_>>()?;
        let bump = canonical_bump(height, block, transaction, event.position, &siblings)?;
        // Source order does not change the sum of the encoded reference widths.
        bytes += raw.len() + bump.len() + 1 + event_index_bytes(ordered.len());
        if bytes > MAX_BEEF_BYTES {
            return Err("BEEF source package exceeds bounds".into());
        }
        if ordered
            .insert((height, event.position), (raw, bump))
            .is_some()
        {
            return Err("duplicate BEEF block position".into());
        }
    }
    check_expected(&exact_ids, expected)?;

    let mut payload = Vec::with_capacity(bytes);
    payload.extend_from_slice(BEEF_V1);
    compact_into(&mut payload, ordered.len() as u64);
    for (_, bump) in ordered.values() {
        payload.extend_from_slice(bump);
    }
    compact_into(&mut payload, ordered.len() as u64);
    for (index, (raw, _)) in ordered.into_values().enumerate() {
        payload.extend_from_slice(&raw);
        payload.push(1);
        compact_into(&mut payload, index as u64);
    }
    Ok(payload)
}

/// Verify exact raw bytes, canonical inclusion paths and an optional independent transaction set.
pub fn verify(
    view: AcceptedView,
    payload: &[u8],
    expected_txids: Option<Vec<String>>,
) -> Result<Vec<SourceEvent>> {
    verify_with_height(view, payload, expected_txids).map(|(events, _)| events)
}

/// Also retain the final authenticated BUMP height without changing SourceEvent JSON.
pub fn verify_with_height(
    view: AcceptedView,
    payload: &[u8],
    expected_txids: Option<Vec<String>>,
) -> Result<(Vec<SourceEvent>, u32)> {
    verify_with_path(view, payload, expected_txids).map(|(events, height, _)| (events, height))
}

/// The path is the unmodified final BUMP slice, returned only after full verification.
pub fn verify_with_path(
    view: AcceptedView,
    payload: &[u8],
    expected_txids: Option<Vec<String>>,
) -> Result<(Vec<SourceEvent>, u32, &[u8])> {
    if payload.len() > MAX_BEEF_BYTES {
        return Err("BEEF source package exceeds bounds".into());
    }
    let branch = Branch::new(view)?;
    let expected = expected_set(expected_txids)?;
    let mut reader = Reader::new(payload);
    if reader.take(4)? != BEEF_V1 {
        return Err("expected the BRC-62 V1 marker".into());
    }
    let count = reader.compact()?;
    if !(1..=MAX_EVENTS as u64).contains(&count) {
        return Err("expected a bounded nonempty BEEF BUMP list".into());
    }
    let paths: Vec<_> = (0..count)
        .map(|_| read_bump(&mut reader, payload))
        .collect::<Result<_>>()?;
    if reader.compact()? != count {
        return Err("expected one BEEF BUMP per source transaction".into());
    }
    let mut events = Vec::with_capacity(paths.len());
    let mut exact_ids = BTreeSet::new();
    let final_path = paths.last().ok_or("missing path")?.encoded;
    let mut previous = None;
    for (index, bump) in paths.into_iter().enumerate() {
        let raw = confirmed_transaction(&mut reader)?;
        if reader.byte()? != 1 || reader.compact()? != index as u64 {
            return Err("expected the transaction's canonical BEEF BUMP reference".into());
        }
        let transaction = hash256(raw);
        if transaction != bump.transaction || !exact_ids.insert(transaction) {
            return Err("BEEF anchor mismatches raw transaction or duplicates an ID".into());
        }
        let block = branch.block(bump.height)?;
        if bump.encoded
            != canonical_bump(
                bump.height,
                block,
                transaction,
                bump.position,
                &bump.siblings,
            )?
        {
            return Err("BEEF BUMP does not match the canonical accepted path".into());
        }
        let at = (bump.height, bump.position);
        if previous.is_some_and(|earlier| earlier >= at) {
            return Err("BEEF transactions are not in selected block order".into());
        }
        previous = Some(at);
        events.push(SourceEvent {
            transaction_hex: hex::encode(raw),
            block_hash: displayed(block.hash),
            position: bump.position,
            siblings: bump.siblings.into_iter().map(displayed).collect(),
        });
    }
    if !reader.remaining().is_empty() {
        return Err("trailing bytes after BEEF source package".into());
    }
    check_expected(&exact_ids, expected)?;
    Ok((
        events,
        previous.ok_or("missing verified position")?.0,
        final_path,
    ))
}

/// Inclusion only. Locate an existing output of the final verified event.
/// The caller still authenticates the Lease script, lineage and unspent path.
pub fn creation_point(view: AcceptedView, payload: &[u8], point: crate::types::Outpoint)
    -> Result<crate::currentness::Point> {
    let (events, height) = verify_with_height(view, payload, None)?;
    let event = events.last().ok_or("missing creation transaction")?;
    let raw = hex::decode(&event.transaction_hex).map_err(|_| "invalid creation bytes")?;
    if displayed(hash256(&raw)) != String::from(point.txid)
        || point.vout as usize >= output_values(&raw)?.len()
    {
        return Err("wrong creation outpoint".into());
    }
    Ok(crate::currentness::Point { height, transaction_index: event.position })
}

/// Output amounts in wire order. Call on the final event returned by verify.
/// Parsing alone does not authenticate a transaction.
pub fn output_values(raw: &[u8]) -> Result<Vec<u64>> {
    crate::bsv_wire::output_values(raw)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn raw_transaction(tag: u8) -> Vec<u8> {
        let mut raw = vec![2, 0, 0, 0, 1];
        raw.extend_from_slice(&[tag; 32]);
        raw.extend_from_slice(&[0, 0, 0, 0, 0, 0xff, 0xff, 0xff, 0xff, 1]);
        raw.extend_from_slice(&546u64.to_le_bytes());
        raw.extend_from_slice(&[1, 0x51, 0, 0, 0, 0]);
        raw
    }

    fn pair(left: Digest, right: Digest) -> Digest {
        let mut pair = [0; 64];
        pair[..32].copy_from_slice(&left);
        pair[32..].copy_from_slice(&right);
        hash256(&pair)
    }

    fn fixture() -> (AcceptedView, [SourceEvent; 2], [String; 2]) {
        let anchor = [0x42; 32];
        let raw = [raw_transaction(7), raw_transaction(8), raw_transaction(9)];
        let [a, b, c] = raw.each_ref().map(|raw| hash256(raw));
        let ab = pair(a, b);
        let cc = pair(c, c);
        let mut header = [0u8; 80];
        header[4..36].copy_from_slice(&anchor);
        header[36..68].copy_from_slice(&pair(ab, cc));
        let block_hash = displayed(hash256(&header));
        let view = AcceptedView {
            schema: VIEW_SCHEMA.into(),
            checkpoint: ViewCheckpoint {
                height: 100,
                block_hash: displayed(anchor),
            },
            headers: vec![hex::encode(header)],
            transaction_counts: [(block_hash.clone(), 3)].into(),
            target: block_hash.clone(),
        };
        let events = [
            SourceEvent {
                transaction_hex: hex::encode(&raw[1]),
                block_hash: block_hash.clone(),
                position: 1,
                siblings: vec![displayed(a), displayed(cc)],
            },
            SourceEvent {
                transaction_hex: hex::encode(&raw[2]),
                block_hash,
                position: 2,
                siblings: vec![displayed(ab)],
            },
        ];
        (view, events, [displayed(b), displayed(c)])
    }

    #[test]
    fn events_are_ordered_and_verify_the_independently_required_set() {
        let (view, events, ids) = fixture();
        let package = export(
            view.clone(),
            events.iter().rev().cloned().collect(),
            Some(ids.to_vec()),
        )
        .unwrap();
        assert_eq!(
            verify(view.clone(), &package, Some(ids.to_vec())).unwrap(),
            events
        );
        let mut outpoint = crate::types::Outpoint {
            txid: ids[1].clone().try_into().unwrap(),
            vout: 0,
        };
        let created = creation_point(view.clone(), &package, outpoint).unwrap();
        assert_eq!((created.height, created.transaction_index), (101, 2));
        outpoint.vout = u32::MAX;
        assert!(creation_point(view.clone(), &package, outpoint).is_err());
        outpoint.vout = 0;
        outpoint.txid = ids[0].clone().try_into().unwrap();
        assert!(creation_point(view.clone(), &package, outpoint).is_err());
        let partial = export(view.clone(), vec![events[1].clone()], None).unwrap();
        assert_eq!(
            verify(view.clone(), &partial, None).unwrap(),
            [events[1].clone()]
        );
        assert!(verify(view, &partial, Some(ids.to_vec()))
            .unwrap_err()
            .contains("independently expected set"));
    }

    #[test]
    fn changed_raw_view_and_duplicate_padding_fail_closed() {
        let (view, events, _) = fixture();
        let package = export(view.clone(), vec![events[1].clone()], None).unwrap();
        // Header byte, depth, node count, anchor offset/hash, sibling offset, flag.
        let duplicate_flag = 5 + 3 + 34 + 1;
        assert_eq!(package[duplicate_flag], 1);
        let mut bad_flag = package.clone();
        bad_flag[duplicate_flag - 1] = 4; // a duplicate-last node must be at the derived offset
        assert!(verify(view.clone(), &bad_flag, None)
            .unwrap_err()
            .contains("canonical accepted path"));

        let mut bad_raw = package.clone();
        let first = package.len() - 2 - (events[1].transaction_hex.len() / 2);
        bad_raw[first + 6] ^= 1;
        assert!(verify(view.clone(), &bad_raw, None)
            .unwrap_err()
            .contains("mismatches raw transaction"));

        let mut wrong_view = view.clone();
        wrong_view.transaction_counts.insert(view.target.clone(), 2);
        assert!(verify(wrong_view, &package, None).is_err());
        let mut empty_view = view;
        empty_view.transaction_counts.clear();
        assert!(verify(empty_view, &package, None).is_err());
    }

    #[test]
    fn duplicate_count_keys_are_refused_before_branch_validation() {
        let (view, _, _) = fixture();
        let value = serde_json::to_string(&view).unwrap();
        let duplicate = value.replace(
            &format!("{{\"{}\":3}}", view.target),
            &format!("{{\"{}\":3,\"{}\":4}}", view.target, view.target),
        );
        assert_ne!(value, duplicate);
        assert!(serde_json::from_str::<AcceptedView>(&duplicate).is_err());
    }
}
