//! First Lease delivery under the fixed-height direct-pay split covenant.
//!
//! The policy context is the 204-byte namespace context followed by 20 credits,
//! zero grace and version 8 (three u32LE fields), then the Lease code SHA-256
//! and exact Free txout SHA-256d. The journal is the 504-byte namespace journal
//! with the V8 tag and a zero observation field, followed by the same policy
//! suffix and the minimum delivery height F as u32LE.
//!
//! The resolver independently authenticates the delivered transaction on an
//! approved native-consensus-valid branch. The branch supplies authorization
//! and Script execution. The delivery must be included at S >= F and its 20
//! Lease credits start at S. F is an absolute height committed at OPEN.

pub mod lineage;

use std::io::Read;

use crate::bitcoin_stream::array;
use crate::direct_auction_source::{
    check_exit_height, finish_witness, SplitLease, INITIAL_CREDITS,
};
use crate::{direct_namespace_source as namespace, field, Result};

pub use namespace::MAX_SOURCE_WITNESS;
pub const TAG: &[u8; 8] = b"YNSDIR08";
pub const VERSION: [u8; 4] = 8u32.to_le_bytes();

const TERMS_BYTES: usize = 8;
const SPLIT_POLICY_BYTES: usize = 64;
const TERMS_OFFSET: usize = namespace::JOURNAL_BYTES;
pub(crate) const VERSION_OFFSET: usize = TERMS_OFFSET + TERMS_BYTES;
const SPLIT_POLICY_OFFSET: usize = VERSION_OFFSET + VERSION.len();
const HEIGHT_OFFSET: usize = SPLIT_POLICY_OFFSET + SPLIT_POLICY_BYTES;

pub const CONTEXT_BYTES: usize =
    namespace::CONTEXT_BYTES + TERMS_BYTES + VERSION.len() + SPLIT_POLICY_BYTES;
pub const JOURNAL_BYTES: usize = HEIGHT_OFFSET + 4;

type Hash = [u8; 32];

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct State {
    current: namespace::State,
    pub minimum_height: u32,
    pub(crate) split: SplitLease,
}

impl State {
    pub fn image(&self) -> Hash {
        self.current.image()
    }

    pub fn is_delivery(&self) -> bool {
        self.current.auction.lease_txid != [0; 32]
    }

    pub fn journal(&self) -> [u8; JOURNAL_BYTES] {
        let mut journal = [0; JOURNAL_BYTES];
        journal[..TERMS_OFFSET].copy_from_slice(&self.current.journal());
        journal[..TAG.len()].copy_from_slice(TAG);
        journal[TERMS_OFFSET..TERMS_OFFSET + 4].copy_from_slice(&INITIAL_CREDITS);
        journal[VERSION_OFFSET..SPLIT_POLICY_OFFSET].copy_from_slice(&VERSION);
        journal[SPLIT_POLICY_OFFSET..SPLIT_POLICY_OFFSET + 32]
            .copy_from_slice(&self.split.code_sha256);
        journal[SPLIT_POLICY_OFFSET + 32..HEIGHT_OFFSET]
            .copy_from_slice(&self.split.free_output_sha256d);
        journal[HEIGHT_OFFSET..].copy_from_slice(&self.minimum_height.to_le_bytes());
        journal
    }

    /// Decode a statement whose proof and policy the caller authenticates separately.
    pub fn from_journal(journal: &[u8; JOURNAL_BYTES]) -> Result<Self> {
        if &journal[..TAG.len()] != TAG
            || journal[TERMS_OFFSET..TERMS_OFFSET + 4] != INITIAL_CREDITS
            || journal[TERMS_OFFSET + 4..VERSION_OFFSET] != [0; 4]
            || journal[VERSION_OFFSET..SPLIT_POLICY_OFFSET] != VERSION
        {
            return Err("unexpected fixed delivery journal tag, version or Lease terms");
        }
        let minimum_height = u32::from_le_bytes(field(journal, HEIGHT_OFFSET));
        check_minimum_height(minimum_height)?;
        let mut inner = field::<{ namespace::JOURNAL_BYTES }>(journal, 0);
        inner[..namespace::TAG.len()].copy_from_slice(namespace::TAG);
        Ok(Self {
            current: namespace::State::from_fixed_delivery_journal(&inner, minimum_height)?,
            minimum_height,
            split: SplitLease {
                code_sha256: field(journal, SPLIT_POLICY_OFFSET),
                free_output_sha256d: field(journal, SPLIT_POLICY_OFFSET + 32),
            },
        })
    }
}

fn check_minimum_height(height: u32) -> Result<()> {
    check_exit_height(height).map_err(|_| "invalid fixed minimum delivery height")
}

/// Replay one bounded seed or continuation from native transaction frames.
///
/// A seed begins with the two policy digests, then the namespace context, label,
/// Path frames and OPEN frame. Both seed and continuation end with a u16LE BID
/// count and the corresponding BID frames, then a u8 delivery flag (0 or 1).
/// Flag 1 is followed by the exact public SETTLE frame. A transaction frame is
/// u32LE length and raw transaction bytes. A settled checkpoint is sealed.
pub fn transition(image: Hash, input: impl Read, previous: Option<State>) -> Result<State> {
    let mut input = input.take(MAX_SOURCE_WITNESS as u64 + 1);
    let mut state = match previous {
        Some(state) => {
            state.current.auction.check_checkpoint(image)?;
            state
        }
        None => {
            let split = SplitLease {
                code_sha256: array(&mut input)?,
                free_output_sha256d: array(&mut input)?,
            };
            let (current, minimum_height) =
                namespace::State::seed_for_timed_lease(image, &mut input, split)?;
            State {
                current,
                minimum_height,
                split,
            }
        }
    };
    check_minimum_height(state.minimum_height)?;
    state.current.check_binding_for_slot(state.minimum_height)?;
    state.current.auction.read_fixed_delivery_tail(
        &mut input,
        state.split,
        state.minimum_height,
    )?;
    finish_witness(input)?;
    Ok(state)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::direct_auction_source::{hash, point, FINAL_SEQUENCE, NONFINAL_SEQUENCE};
    use crate::direct_namespace_source::tests::{free, lock, seed_for_slot, DIRECT_CODE};

    const IMAGE: Hash = [1; 32];
    const LEASE_CODE: u8 = 0x61;
    const HEIGHT: u32 = 350;
    const SPONSOR: ([u8; 36], u32) = ([0x55; 36], FINAL_SEQUENCE);
    const EMPTY_TAIL: &[u8] = &[0; 3];

    fn frame(
        witness: &mut Vec<u8>,
        inputs: &[([u8; 36], u32)],
        outputs: &[(u64, Vec<u8>)],
        locktime: u32,
    ) -> [u8; 32] {
        let mut raw = vec![2, 0, 0, 0, inputs.len() as u8];
        for (point, sequence) in inputs {
            raw.extend_from_slice(point);
            raw.push(0);
            raw.extend_from_slice(&sequence.to_le_bytes());
        }
        raw.push(outputs.len() as u8);
        for (amount, script) in outputs {
            raw.extend_from_slice(&amount.to_le_bytes());
            raw.push(script.len() as u8);
            raw.extend_from_slice(script);
        }
        raw.extend_from_slice(&locktime.to_le_bytes());
        witness.extend_from_slice(&(raw.len() as u32).to_le_bytes());
        witness.extend_from_slice(&raw);
        hash(&hash(&raw))
    }

    fn wallet() -> Vec<u8> {
        [&[0x76, 0xa9, 0x14][..], &[11; 20], &[0x88, 0xac]].concat()
    }

    fn seed(allocated: bool, height: u32) -> Vec<u8> {
        let mut bytes = hash(&[LEASE_CODE]).to_vec();
        let (amount, script) = free();
        let output = [&amount.to_le_bytes()[..], &[script.len() as u8], &script].concat();
        bytes.extend_from_slice(&hash(&hash(&output)));
        bytes.extend_from_slice(&seed_for_slot(true, allocated, height));
        bytes
    }

    fn auction() -> State {
        transition(IMAGE, seed(true, HEIGHT).as_slice(), None).unwrap()
    }

    fn delivery_inputs(state: &State) -> [([u8; 36], u32); 3] {
        let head = state.current.auction.auction_tip_txid;
        [
            (point(&head, 0), NONFINAL_SEQUENCE),
            (point(&head, 1), NONFINAL_SEQUENCE),
            SPONSOR,
        ]
    }

    fn lease_fields(state: &State) -> [u8; 129] {
        let mut fields = [0; 129];
        fields[0] = 3;
        fields[1..33].copy_from_slice(&state.current.auction.round);
        fields[33..53].copy_from_slice(&state.current.auction.owner);
        fields[53..85].copy_from_slice(&state.current.auction.zone);
        fields[85..89].copy_from_slice(&INITIAL_CREDITS);
        fields[97..].copy_from_slice(&state.split.free_output_sha256d);
        fields
    }

    fn settlement(
        inputs: &[([u8; 36], u32)],
        outputs: &[(u64, Vec<u8>)],
        locktime: u32,
    ) -> (Vec<u8>, Hash) {
        let mut bytes = vec![0, 0, 1];
        let txid = frame(&mut bytes, inputs, outputs, locktime);
        (bytes, txid)
    }

    #[test]
    fn lineage_tracks_delivery_outpoint_and_only_one_continuation() {
        use lineage::Lineage;
        let opened = auction();
        let mut fields = lease_fields(&opened);
        let (settle, txid) = settlement(
            &delivery_inputs(&opened),
            &[(22_000, lock(&fields, LEASE_CODE))],
            HEIGHT - 1,
        );
        let delivery = transition(IMAGE, settle.as_slice(), Some(opened)).unwrap();
        assert!(Lineage::start(opened, &settle[3..]).is_err());
        let origin = Lineage::start(delivery, &settle[3..]).unwrap();
        assert_eq!(origin.endpoint().0, point(&txid, 0));

        fields[53..85].fill(23);
        let successor = (22_000, lock(&fields, LEASE_CODE));
        let inputs = [(origin.endpoint().0, FINAL_SEQUENCE), ([77; 36], FINAL_SEQUENCE)];
        let mut duplicate = Vec::new();
        frame(&mut duplicate, &inputs, &[successor.clone(), successor.clone()], 0);
        assert_eq!(origin.advance(&duplicate), Err("multiple Lease successors in one generation"));
        let mut update = Vec::new();
        let id = frame(&mut update, &inputs, &[successor], 0);
        let head = origin.advance(&update).unwrap();
        assert_eq!(head.delivery(), &delivery);
        assert_eq!(head.endpoint().0, point(&id, 0));
        assert_ne!(head.endpoint().1, origin.endpoint().1);
        assert!(head.advance(&update).is_err());
        fields[1] ^= 1;
        let mut wrong = Vec::new();
        frame(&mut wrong, &inputs, &[(22_000, lock(&fields, LEASE_CODE))], 0);
        assert!(origin.advance(&wrong).is_err());
    }

    #[test]
    fn fixed_delivery_seals_same_namespace_after_paid_bid() {
        let opened = auction();
        let previous = opened.current.auction;
        let new_quote = (previous.quote * 17).div_ceil(16);
        let mut fields = [0; 137];
        fields[1..33].copy_from_slice(&previous.round);
        fields[33..53].fill(11);
        fields[53..85].fill(12);
        fields[85..93].copy_from_slice(&new_quote.to_le_bytes());
        fields[93..97].copy_from_slice(&HEIGHT.to_le_bytes());
        fields[97..129].fill(13);
        fields[129..].copy_from_slice(&(previous.quote + new_quote).to_le_bytes());
        let control = lock(&fields, DIRECT_CODE);
        fields[0] = 1;
        let auction = lock(&fields, DIRECT_CODE);
        let reimbursement = [&[0x76, 0xa9, 0x14][..], &previous.owner, &[0x88, 0xac]].concat();
        let mut bid = vec![1, 0];
        let inputs = delivery_inputs(&opened).map(|(point, _)| (point, FINAL_SEQUENCE));
        let tip = frame(
            &mut bid,
            &inputs,
            &[
                (21_999, control),
                (1, auction),
                (previous.quote, reimbursement),
                (new_quote - previous.quote, wallet()),
            ],
            0,
        );
        bid.push(0);
        let prior = State::from_journal(&opened.journal()).unwrap();
        let leading = transition(IMAGE, bid.as_slice(), Some(prior)).unwrap();
        assert_eq!(leading.current.auction.auction_tip_txid, tip);
        assert_eq!(leading.current.auction.owner, [11; 20]);
        assert_eq!(leading.current.auction.zone, [12; 32]);
        assert_eq!(leading.current.free_outpoint, opened.current.free_outpoint);

        let (settled, txid) = settlement(
            &delivery_inputs(&leading),
            &[(22_000, lock(&lease_fields(&leading), LEASE_CODE))],
            HEIGHT - 1,
        );
        let delivered = transition(IMAGE, settled.as_slice(), Some(leading)).unwrap();
        assert!(delivered.is_delivery());
        assert_eq!(delivered.current.auction.lease_txid, txid);
        let journal = delivered.journal();
        assert_eq!(CONTEXT_BYTES, 280);
        assert_eq!(journal.len(), 584);
        assert_eq!(&journal[..8], TAG);
        assert_eq!(&journal[368..404], &[0; 36]);
        assert_eq!(&journal[504..516], &[20, 0, 0, 0, 0, 0, 0, 0, 8, 0, 0, 0]);
        assert_eq!(&journal[580..584], &HEIGHT.to_le_bytes());
        assert_eq!(State::from_journal(&journal), Ok(delivered));
        assert!(transition(IMAGE, EMPTY_TAIL, Some(delivered)).is_err());

        let mut combined = seed(true, HEIGHT);
        combined.truncate(combined.len() - EMPTY_TAIL.len());
        combined.extend_from_slice(&bid[..bid.len() - 1]);
        combined.extend_from_slice(&settled[2..]);
        assert_eq!(transition(IMAGE, combined.as_slice(), None), Ok(delivered));
    }

    #[test]
    fn fixed_delivery_rejects_fake_inputs_early_lock_and_modified_outputs() {
        let state = auction();
        let inputs = delivery_inputs(&state);
        let fields = lease_fields(&state);
        let lease = (22_000, lock(&fields, LEASE_CODE));

        let assert_rejected = |inputs: &[([u8; 36], u32)], outputs: &[(u64, Vec<u8>)], time| {
            let (bytes, _) = settlement(inputs, outputs, time);
            assert!(transition(IMAGE, bytes.as_slice(), Some(state)).is_err());
        };
        let outputs = std::slice::from_ref(&lease);
        assert_rejected(&inputs, outputs, HEIGHT - 2);
        assert_rejected(&inputs, outputs, HEIGHT);
        assert_rejected(&inputs[..2], outputs, HEIGHT - 1);
        for side in 0..=1 {
            let mut wrong = inputs;
            wrong[side].0[0] ^= 1;
            assert_rejected(&wrong, outputs, HEIGHT - 1);
            let mut wrong = inputs;
            wrong[side].1 = FINAL_SEQUENCE;
            assert_rejected(&wrong, outputs, HEIGHT - 1);
        }
        let mut cross = inputs;
        cross.swap(0, 1);
        assert_rejected(&cross, outputs, HEIGHT - 1);
        let mut duplicate = inputs;
        duplicate[2].0 = duplicate[0].0;
        assert_rejected(&duplicate, outputs, HEIGHT - 1);

        // Round, winner, Zone, credits, reserved bytes and Free commitment.
        for offset in [1, 33, 53, 85, 89, 97] {
            let mut changed = fields;
            changed[offset] ^= 1;
            assert_rejected(&inputs, &[(22_000, lock(&changed, LEASE_CODE))], HEIGHT - 1);
        }
        assert_rejected(&inputs, &[(22_000, lock(&fields, DIRECT_CODE))], HEIGHT - 1);
        assert_rejected(&inputs, &[(21_999, lease.1.clone())], HEIGHT - 1);
        assert_rejected(&inputs, &[lease, (1, wallet())], HEIGHT - 1);
        assert_rejected(&inputs, &[free()], HEIGHT - 1);
    }

    #[test]
    fn fixed_delivery_checkpoints_require_their_own_version_and_round() {
        let seeded = auction();
        let journal = seeded.journal();
        assert_eq!(State::from_journal(&journal), Ok(seeded));
        for offset in [7, 368, 504, 508, 512, 580] {
            let mut mutated = journal;
            mutated[offset] ^= 1;
            assert!(State::from_journal(&mutated).is_err());
        }
        assert!(transition([5; 32], EMPTY_TAIL, Some(seeded)).is_err());
        assert!(transition(IMAGE, &[0, 0, 0, 0][..], Some(seeded)).is_err());
        assert!(transition(IMAGE, seed(false, HEIGHT).as_slice(), None).is_err());
        assert!(transition(IMAGE, seed(true, 1).as_slice(), None).is_err());
        assert!(transition(IMAGE, seed(true, 500_000_000).as_slice(), None).is_err());
    }
}
