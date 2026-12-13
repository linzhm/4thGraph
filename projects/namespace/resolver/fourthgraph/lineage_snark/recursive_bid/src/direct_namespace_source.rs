//! Bind the direct auction to a canonical label allocated from an approved Path root.
//!
//! The caller approves the empty Path root outpoint and covenant hashes and
//! authenticates the auction endpoints on a selected native-valid BSV chain.
//! The receipt binds the exact ancestry to those endpoints.

use std::io::Read;

use crate::bitcoin_stream::array;
use crate::direct_auction_source::{
    self as auction, checked_direct_free, hash, point, Output, SplitLease,
    Transaction, FINAL_SEQUENCE,
};
use crate::{field, Result};

pub const TAG: &[u8; 8] = b"YNSDIR02";
pub const CONTEXT_BYTES: usize = auction::CONTEXT_BYTES + 64;
pub const JOURNAL_BYTES: usize = auction::JOURNAL_BYTES + 100;
pub use auction::MAX_SOURCE_WITNESS;

const ALPHABET: &[u8] = b"abcdefghijklmnopqrstuvwxyz0123456789-";
const FLAGS: usize = ALPHABET.len();
const MAX_LABEL: usize = 63;
const PATH_RESERVE: u64 = 3_000;

type Hash = [u8; 32];
type Outpoint = [u8; 36];

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct State {
    pub auction: auction::State,
    pub path_code_sha256: Hash,
    pub label_sha256: Hash,
    pub free_outpoint: Outpoint,
}

impl State {
    pub fn image(&self) -> Hash {
        self.auction.image
    }

    pub fn journal(&self) -> [u8; JOURNAL_BYTES] {
        let mut journal = [0; JOURNAL_BYTES];
        journal[..auction::JOURNAL_BYTES].copy_from_slice(&self.auction.journal());
        journal[..8].copy_from_slice(TAG);
        journal[404..436].copy_from_slice(&self.path_code_sha256);
        journal[436..468].copy_from_slice(&self.label_sha256);
        journal[468..].copy_from_slice(&self.free_outpoint);
        journal
    }

    pub(crate) fn from_fixed_delivery_journal(
        journal: &[u8; JOURNAL_BYTES],
        slot: u32,
    ) -> Result<Self> {
        if &journal[..8] != TAG {
            return Err("unexpected direct namespace journal tag");
        }
        let mut direct = field::<{ auction::JOURNAL_BYTES }>(journal, 0);
        direct[..8].copy_from_slice(auction::TAG);
        let state = Self {
            auction: auction::State::from_fixed_delivery_journal(&direct)?,
            path_code_sha256: field(journal, 404),
            label_sha256: field(journal, 436),
            free_outpoint: field(journal, 468),
        };
        state.check_binding_for_slot(slot)?;
        Ok(state)
    }

    pub(crate) fn check_binding_for_slot(&self, slot: u32) -> Result<()> {
        if self.free_outpoint[..32] == [0; 32]
            || self.free_outpoint[32..] != [0; 4]
            || self.auction.round
                != self
                    .auction
                    .auction_round_for_slot(&self.free_outpoint, slot)
        {
            return Err("direct namespace round differs from the actual allocated Free");
        }
        Ok(())
    }

    pub(crate) fn seed_for_timed_lease(
        image: Hash,
        input: &mut impl Read,
        split: SplitLease,
    ) -> Result<(Self, u32)> {
        let mut state = Self::seed_path_for_lease(image, input, split)?;
        let exit_height = state
            .auction
            .open_timed_from_free(input, state.free_outpoint)?;
        Ok((state, exit_height))
    }

    fn seed_path_for_lease(
        image: Hash,
        input: &mut impl Read,
        split: SplitLease,
    ) -> Result<Self> {
        let context: [u8; CONTEXT_BYTES] = array(input)?;
        let auction = auction::State::new_context(image, field(&context, 0))?;
        let path_code_sha256 = field(&context, auction::CONTEXT_BYTES);
        let label_sha256 = field(&context, auction::CONTEXT_BYTES + 32);

        let size = usize::from(array::<1>(input)?[0]);
        let mut buffer = [0; MAX_LABEL];
        let label = buffer
            .get_mut(..size)
            .ok_or("namespace label exceeds size limit")?;
        input
            .read_exact(label)
            .map_err(|_| "truncated direct namespace label")?;
        if label.is_empty()
            || label.first() == Some(&b'-')
            || label.last() == Some(&b'-')
            || label.iter().any(|char| !ALPHABET.contains(char))
        {
            return Err("expected a canonical direct namespace label");
        }
        if hash(label) != label_sha256 {
            return Err("namespace label differs from its approved digest");
        }

        let free_outpoint = allocate(input, label, &path_code_sha256, &auction, split)?;
        Ok(Self {
            auction,
            path_code_sha256,
            label_sha256,
            free_outpoint,
        })
    }
}

fn path_lock(output: &Output, size: usize) -> Result<(&[u8], &[u8])> {
    let length = size as u8;
    let script = output.lock.as_slice();
    let (push, start) = if length < 76 {
        (script.starts_with(&[length]), 1)
    } else {
        (script.starts_with(&[0x4c, length]), 2)
    };
    if output.amount != PATH_RESERVE
        || !push
        || script.len() <= start + size + 1
        || script[start + size] != 0xab
    {
        return Err("expected the canonical direct namespace Path output");
    }
    Ok((&script[start..start + size], &script[start + size + 1..]))
}

fn allocate(
    input: &mut impl Read,
    label: &[u8],
    path_code_sha256: &Hash,
    auction: &auction::State,
    split: SplitLease,
) -> Result<Outpoint> {
    let count = usize::from(u16::from_le_bytes(array(input)?));
    if !(label.len()..=FLAGS * label.len()).contains(&count) {
        return Err("unexpected direct namespace Path frame count");
    }
    let mut previous = auction.root_outpoint;
    let mut flags = [0; FLAGS];
    let mut depth = 0;
    for index in 0..count {
        let tx = Transaction::read(input, 2, 3)?;
        if tx.inputs[0].point != previous
            || tx.locktime != 0
            || tx
                .inputs
                .iter()
                .any(|input| input.sequence != FINAL_SEQUENCE)
        {
            return Err("expansion does not consume the actual ordered Path and final sponsor");
        }
        let (parent, child, parent_index) = match tx.outputs.as_slice() {
            [parent, child] => (parent, child, 0),
            [_, parent, child] => (parent, child, 1),
            _ => return Err("expected both direct namespace Path outputs"),
        };
        let (parent_fields, parent_code) = path_lock(parent, FLAGS + depth)?;
        let (child_fields, child_code) = path_lock(child, FLAGS + depth + 1)?;
        let char = child_fields[FLAGS + depth];
        let ordinal = ALPHABET
            .iter()
            .position(|item| *item == char)
            .ok_or("invalid Path character")?;
        if flags[ordinal] != 0 || (char == b'-' && (depth == 0 || depth == MAX_LABEL - 1)) {
            return Err("expected an unallocated canonical Path branch");
        }
        flags[ordinal] = 1;
        let prefix = &label[..depth];
        if parent_fields[..FLAGS] != flags
            || parent_fields[FLAGS..] != *prefix
            || child_fields[..FLAGS] != [0; FLAGS]
            || child_fields[FLAGS..FLAGS + depth] != *prefix
            || parent_code != child_code
            || hash(child_code) != *path_code_sha256
        {
            return Err("incorrect direct namespace Path transitions or approved covenant code");
        }
        match (char, parent_index) {
            (b'-', 0) => {}
            (b'-', _) | (_, 0) => return Err("unexpected direct namespace Free output position"),
            _ => checked_direct_free(&tx.outputs[0], &auction.lock_sha256)?,
        }

        if char != label[depth] {
            previous = point(&tx.txid, parent_index);
            continue;
        }
        depth += 1;
        if depth == label.len() {
            if index + 1 != count {
                return Err("expected requested Free allocation as the final Path frame");
            }
            split.check_free(&tx.outputs[0])?;
            return Ok(point(&tx.txid, 0));
        }
        flags = [0; FLAGS];
        previous = point(&tx.txid, parent_index + 1);
    }
    Err("Path has not allocated the requested direct namespace label")
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

    const PATH_CODE: u8 = 0x51;
    pub(crate) const DIRECT_CODE: u8 = 0x52;
    pub(crate) const FLOOR: u64 = 67_200;

    pub(crate) fn lock(fields: &[u8], code: u8) -> Vec<u8> {
        let mut script = Vec::new();
        if fields.len() >= 76 {
            script.push(0x4c);
        }
        script.push(fields.len() as u8);
        script.extend_from_slice(fields);
        script.extend_from_slice(&[0xab, code]);
        script
    }

    fn path(prefix: &[u8], allocated: &[u8]) -> (u64, Vec<u8>) {
        let mut flags = [0; FLAGS];
        for char in allocated {
            let index = ALPHABET.iter().position(|item| item == char).unwrap();
            flags[index] = 1;
        }
        let fields = [flags.as_slice(), prefix].concat();
        (PATH_RESERVE, lock(&fields, PATH_CODE))
    }

    pub(crate) fn free() -> (u64, Vec<u8>) {
        let mut fields = [0; 97];
        fields[0] = 2;
        (22_000, lock(&fields, DIRECT_CODE))
    }

    // Synthetic frames exercise ancestry and journal binding without executing BSV Script.
    pub(crate) fn frame(
        witness: &mut Vec<u8>,
        previous: &Outpoint,
        outputs: &[(u64, Vec<u8>)],
    ) -> Hash {
        let mut raw = vec![2, 0, 0, 0, 2];
        for input in [previous, &[0x55; 36]] {
            raw.extend_from_slice(input);
            raw.extend_from_slice(&[0, 0xff, 0xff, 0xff, 0xff]);
        }
        raw.push(outputs.len() as u8);
        for (amount, script) in outputs {
            raw.extend_from_slice(&amount.to_le_bytes());
            raw.push(script.len() as u8);
            raw.extend_from_slice(script);
        }
        raw.extend_from_slice(&[0; 4]);
        witness.extend_from_slice(&(raw.len() as u32).to_le_bytes());
        witness.extend_from_slice(&raw);
        hash(&hash(&raw))
    }

    pub(crate) fn seed_for_slot(
        keep_sibling_flag: bool,
        use_real_free: bool,
        slot: u32,
    ) -> Vec<u8> {
        let root = point(&[3; 32], 0);
        let mut context = [0; CONTEXT_BYTES];
        context[32..64].copy_from_slice(&[4; 32]);
        context[64..96].copy_from_slice(&hash(&[DIRECT_CODE]));
        context[96..132].copy_from_slice(&root);
        context[132..140].copy_from_slice(&FLOOR.to_le_bytes());
        context[140..172].copy_from_slice(&hash(&[PATH_CODE]));
        context[172..204].copy_from_slice(&hash(b"a-b"));

        let mut witness = context.to_vec();
        witness.extend_from_slice(b"\x03a-b\x04\x00");
        let a = frame(
            &mut witness,
            &root,
            &[free(), path(b"", b"a"), path(b"a", b"")],
        );
        let ax = frame(
            &mut witness,
            &point(&a, 2),
            &[free(), path(b"a", b"x"), path(b"ax", b"")],
        );
        let parent_mask: &[u8] = if keep_sibling_flag { b"x-" } else { b"-" };
        let hyphen = frame(
            &mut witness,
            &point(&ax, 1),
            &[path(b"a", parent_mask), path(b"a-", b"")],
        );
        let ab = frame(
            &mut witness,
            &point(&hyphen, 1),
            &[free(), path(b"a-", b"b"), path(b"a-b", b"")],
        );
        let free = point(&ab, if use_real_free { 0 } else { 1 });

        let auction = auction::State::new_context([1; 32], field(&context, 0)).unwrap();
        let mut next = [0; 137];
        next[1..33].copy_from_slice(&auction.auction_round_for_slot(&free, slot));
        next[33..53].copy_from_slice(&[6; 20]);
        next[85..93].copy_from_slice(&FLOOR.to_le_bytes());
        next[93..97].copy_from_slice(&slot.to_le_bytes());
        let weight_hash = hash(&[&next[33..53], &FLOOR.to_le_bytes()].concat());
        next[97..129].copy_from_slice(&weight_hash);
        next[129..137].copy_from_slice(&FLOOR.to_le_bytes());
        let control = lock(&next, DIRECT_CODE);
        next[0] = 1;
        let auction = lock(&next, DIRECT_CODE);
        let payment = [&[0x76, 0xa9, 0x14][..], &[5; 20], &[0x88, 0xac]].concat();
        frame(
            &mut witness,
            &free,
            &[(21_999, control), (1, auction), (FLOOR, payment)],
        );
        witness.extend_from_slice(&[0; 3]);
        witness
    }

    const HEIGHT: u32 = 350;

    fn checkpoint(keep_sibling_flag: bool, use_real_free: bool) -> Result<(State, u32)> {
        let (amount, script) = free();
        let output = [&amount.to_le_bytes()[..], &[script.len() as u8], &script].concat();
        let split = SplitLease { code_sha256: [0; 32], free_output_sha256d: hash(&hash(&output)) };
        let witness = seed_for_slot(keep_sibling_flag, use_real_free, HEIGHT);
        State::seed_for_timed_lease([1; 32], &mut witness.as_slice(), split)
    }

    #[test]
    fn exact_path_and_auction_bindings_survive_the_checkpoint() {
        let (state, height) = checkpoint(true, true).unwrap();
        assert_eq!(height, HEIGHT);
        let journal = state.journal();
        assert_eq!(journal.len(), 504);
        assert_eq!(&journal[..8], TAG);
        assert_eq!(state.label_sha256, hash(b"a-b"));
        assert_eq!(
            state.auction.auction_round_for_slot(&state.free_outpoint, HEIGHT),
            state.auction.round
        );
        assert_eq!(State::from_fixed_delivery_journal(&journal, HEIGHT), Ok(state));
        let mut incorrect_free = journal;
        incorrect_free[468] ^= 1;
        assert!(State::from_fixed_delivery_journal(&incorrect_free, HEIGHT).is_err());
    }

    #[test]
    fn rejects_changed_sibling_flags_and_open_from_another_output() {
        assert!(checkpoint(false, true).is_err());
        assert!(checkpoint(true, false).is_err());
    }
}
