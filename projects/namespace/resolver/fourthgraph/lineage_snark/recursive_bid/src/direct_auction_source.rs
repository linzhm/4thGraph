//! Replay the direct-payment auction from an approved Root through an exact Lease.
//!
//! The caller establishes inclusion on its selected native-valid BSV chain and
//! authenticates any preceding receipt. That chain executes the approved payout
//! covenant and the attester signatures. This relation checks transaction ancestry,
//! money totals and delivery against the actual serialized frames.

use std::io::{Read, Take};

use risc0_zkvm::sha::{Impl as Sha, Sha256};

use crate::bitcoin_stream::{array, compact_size, skip, HashingRead};
use crate::{field, Result, MAX_MONEY};

pub const TAG: &[u8; 8] = b"YNSDIR01";
pub const CONTEXT_BYTES: usize = 140;
pub const JOURNAL_BYTES: usize = 404;
pub const MAX_SOURCE_WITNESS: usize = 100 * 1024 * 1024;
pub const MAX_TX_BYTES: usize = [262_144, 16 << 20][cfg!(feature = "gated-v8") as usize];
// Starting at one satoshi gives 544 increases before reaching the money limit.
pub const MAX_BIDS: usize = 544;

pub(crate) const RESERVE: u64 = 22_000;
pub(crate) const INITIAL_CREDITS: [u8; 4] = 20u32.to_le_bytes();
const AUCTION_STATE_BYTES: u8 = 137;
const BASE_STATE_BYTES: u8 = 97;
const SPLIT_LEASE_STATE_BYTES: u8 = 129;
const MAX_TOTAL_WEIGHT: u64 = 17 * (MAX_MONEY - RESERVE);
const MAX_BID_OUTPUTS: usize = 2 + 1 + 6 + MAX_BIDS;
pub(crate) const FINAL_SEQUENCE: u32 = u32::MAX;
pub(crate) const NONFINAL_SEQUENCE: u32 = FINAL_SEQUENCE - 1;
pub(crate) const HEIGHT_LIMIT: u32 = 500_000_000;
type Hash = [u8; 32];
type Outpoint = [u8; 36];

/// The short Lease lock and the exact Free txout it can later restore.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) struct SplitLease {
    pub(crate) code_sha256: Hash,
    pub(crate) free_output_sha256d: Hash,
}

impl SplitLease {
    pub(crate) fn check_free(&self, output: &Output) -> Result<()> {
        if output.wire_hash() != self.free_output_sha256d {
            return Err("Free output differs from the approved serialized output commitment");
        }
        Ok(())
    }

    pub(crate) fn lease_fields<'a>(&self, output: &'a Output, round: &Hash) -> Result<&'a [u8]> {
        let fields = checked_lock(output, SPLIT_LEASE_STATE_BYTES, 3, &self.code_sha256)?;
        if fields[97..] != self.free_output_sha256d {
            return Err("Lease output does not preserve the approved Free output commitment");
        }
        check_lease_fields(output, fields, round)
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct State {
    pub image: Hash,
    pub chain: Hash,
    pub domain: Hash,
    pub lock_sha256: Hash,
    pub root_outpoint: Outpoint,
    pub floor: u64,
    pub open_txid: Hash,
    pub auction_tip_txid: Hash,
    pub lease_txid: Hash,
    pub round: Hash,
    pub owner: [u8; 20],
    pub zone: Hash,
    pub quote: u64,
    pub observation: [u8; 36],
}

impl State {
    pub fn journal(&self) -> [u8; JOURNAL_BYTES] {
        let mut journal = [0; JOURNAL_BYTES];
        journal[..8].copy_from_slice(TAG);
        journal[8..40].copy_from_slice(&self.image);
        journal[40..72].copy_from_slice(&self.chain);
        journal[72..104].copy_from_slice(&self.domain);
        journal[104..136].copy_from_slice(&self.lock_sha256);
        journal[136..172].copy_from_slice(&self.root_outpoint);
        journal[172..180].copy_from_slice(&self.floor.to_le_bytes());
        journal[180..212].copy_from_slice(&self.open_txid);
        journal[212..244].copy_from_slice(&self.auction_tip_txid);
        journal[244..276].copy_from_slice(&self.lease_txid);
        journal[276..308].copy_from_slice(&self.round);
        journal[308..328].copy_from_slice(&self.owner);
        journal[328..360].copy_from_slice(&self.zone);
        journal[360..368].copy_from_slice(&self.quote.to_le_bytes());
        journal[368..].copy_from_slice(&self.observation);
        journal
    }

    /// Decode a statement whose receipt the caller has authenticated.
    pub(crate) fn from_fixed_delivery_journal(journal: &[u8; JOURNAL_BYTES]) -> Result<Self> {
        if &journal[..8] != TAG {
            return Err("unexpected direct auction journal tag");
        }
        let state = Self {
            image: field(journal, 8),
            chain: field(journal, 40),
            domain: field(journal, 72),
            lock_sha256: field(journal, 104),
            root_outpoint: field(journal, 136),
            floor: u64::from_le_bytes(field(journal, 172)),
            open_txid: field(journal, 180),
            auction_tip_txid: field(journal, 212),
            lease_txid: field(journal, 244),
            round: field(journal, 276),
            owner: field(journal, 308),
            zone: field(journal, 328),
            quote: u64::from_le_bytes(field(journal, 360)),
            observation: field(journal, 368),
        };
        state.check_frontier()?;
        Ok(state)
    }

    fn check_policy(&self) -> Result<()> {
        if !(1..=MAX_MONEY - RESERVE).contains(&self.floor) || self.root_outpoint[..32] == [0; 32] {
            return Err("invalid direct auction floor or approved Root outpoint");
        }
        Ok(())
    }

    fn check_frontier(&self) -> Result<()> {
        self.check_policy()?;
        if self.open_txid == [0; 32]
            || self.auction_tip_txid == [0; 32]
            || !(self.floor..=MAX_MONEY - RESERVE).contains(&self.quote)
        {
            return Err("invalid direct auction frontier");
        }
        if self.observation != [0; 36] {
            return Err("fixed delivery does not carry an observation");
        }
        Ok(())
    }

    pub(crate) fn new_context(image: Hash, context: [u8; CONTEXT_BYTES]) -> Result<Self> {
        let state = Self {
            image,
            chain: field(&context, 0),
            domain: field(&context, 32),
            lock_sha256: field(&context, 64),
            root_outpoint: field(&context, 96),
            floor: u64::from_le_bytes(field(&context, 132)),
            open_txid: [0; 32],
            auction_tip_txid: [0; 32],
            lease_txid: [0; 32],
            round: [0; 32],
            owner: [0; 20],
            zone: [0; 32],
            quote: 0,
            observation: [0; 36],
        };
        state.check_policy()?;
        Ok(state)
    }

    pub(crate) fn auction_round_for_slot(&self, free: &Outpoint, slot: u32) -> Hash {
        let mut round_bytes = [0; 72];
        round_bytes[..32].copy_from_slice(&self.domain);
        round_bytes[32..68].copy_from_slice(free);
        round_bytes[68..].copy_from_slice(&slot.to_le_bytes());
        hash(&round_bytes)
    }

    pub(crate) fn open_timed_from_free(
        &mut self,
        input: &mut impl Read,
        free: Outpoint,
    ) -> Result<u32> {
        let open = Transaction::read(input, 2, 9)?;
        let fields = checked_lock(&open.outputs[0], AUCTION_STATE_BYTES, 0, &self.lock_sha256)?;
        let exit_height = u32::from_le_bytes(field(fields, 93));
        check_exit_height(exit_height)?;
        self.accept_open(open, free, exit_height)?;
        Ok(exit_height)
    }

    fn accept_open(&mut self, open: Transaction, free: Outpoint, slot: u32) -> Result<()> {
        if open.inputs[0].point != free || open.locktime != 0 {
            return Err("OPEN does not spend the actual Free");
        }
        self.round = self.auction_round_for_slot(&free, slot);
        let pair = self.pair(&open, slot)?;
        if pair.quote != self.floor {
            return Err("OPEN quote differs from the approved floor");
        }
        let mut first_weight = [0; 28];
        first_weight[..20].copy_from_slice(&pair.owner);
        first_weight[20..].copy_from_slice(&pair.quote.to_le_bytes());
        if pair.weight_total != pair.quote || pair.weight_hash != hash(&first_weight) {
            return Err("OPEN does not commit the initial bidder weight");
        }
        payments(&open, pair.quote)?;
        self.open_txid = open.txid;
        self.accept_pair(open.txid, pair);
        Ok(())
    }

    fn pair(&self, tx: &Transaction, slot: u32) -> Result<Pair> {
        let [control, auction, ..] = tx.outputs.as_slice() else {
            return Err("direct auction transaction is missing the C/A pair");
        };
        let fields = checked_lock(control, AUCTION_STATE_BYTES, 0, &self.lock_sha256)?;
        if control.amount != RESERVE - 1
            || auction.amount != 1
            || !auction.lock.starts_with(&[0x4c, AUCTION_STATE_BYTES, 1])
            || auction.lock.get(3..) != control.lock.get(3..)
            || fields[1..33] != self.round
            || fields[93..97] != slot.to_le_bytes()
        {
            return Err("expected exact paired reserves, round and approved lock");
        }
        let quote = u64::from_le_bytes(field(fields, 85));
        let weight_total = u64::from_le_bytes(field(fields, 129));
        if !(self.floor..=MAX_MONEY - RESERVE).contains(&quote)
            || !(quote..=MAX_TOTAL_WEIGHT).contains(&weight_total)
        {
            return Err("invalid direct auction quote or weight total");
        }
        Ok(Pair {
            owner: field(fields, 33),
            zone: field(fields, 53),
            quote,
            weight_hash: field(fields, 97),
            weight_total,
        })
    }

    fn accept_pair(&mut self, txid: Hash, pair: Pair) {
        self.auction_tip_txid = txid;
        self.owner = pair.owner;
        self.zone = pair.zone;
        self.quote = pair.quote;
    }

    fn require_predecessor_pair(&self, tx: &Transaction) -> Result<()> {
        if tx.inputs[0].point != point(&self.auction_tip_txid, 0)
            || tx.inputs[1].point != point(&self.auction_tip_txid, 1)
        {
            return Err("transaction does not consume the actual ordered predecessor C/A outputs");
        }
        Ok(())
    }

    fn bid(&mut self, tx: Transaction, slot: u32) -> Result<()> {
        self.require_predecessor_pair(&tx)?;
        let pair = self.pair(&tx, slot)?;
        let refund = tx
            .outputs
            .get(2)
            .ok_or("BID has no previous bidder reimbursement")?;
        if tx.locktime != 0
            || pair.quote * 16 < self.quote * 17
            || refund.amount != self.quote
            || p2pkh_owner(&refund.lock) != Some(&self.owner)
        {
            return Err("BID increase or actual previous bidder reimbursement differs");
        }
        payments(&tx, pair.quote)?;
        self.accept_pair(tx.txid, pair);
        Ok(())
    }

    pub(crate) fn check_checkpoint(&self, image: Hash) -> Result<()> {
        self.check_frontier()?;
        if self.image != image || self.lease_txid != [0; 32] {
            return Err("direct auction checkpoint is sealed or has a different image");
        }
        Ok(())
    }

    fn read_bids(&mut self, input: &mut impl Read, slot: u32) -> Result<()> {
        let bid_count = u16::from_le_bytes(array(input)?) as usize;
        // Across recursive steps the authenticated checkpoint carries the prior
        // quote, so the same monotonic increases cap the total BID count.
        if bid_count > MAX_BIDS {
            return Err("too many direct auction BID frames in this proof step");
        }
        for _ in 0..bid_count {
            self.bid(Transaction::read(input, 3, MAX_BID_OUTPUTS)?, slot)?;
        }
        Ok(())
    }

    pub(crate) fn read_fixed_delivery_tail(
        &mut self,
        input: &mut impl Read,
        split: SplitLease,
        minimum_height: u32,
    ) -> Result<()> {
        self.read_bids(input, minimum_height)?;
        match array::<1>(input)?[0] {
            0 => {}
            1 => self.settle_at_height(Transaction::read(input, 3, 1)?, split, minimum_height)?,
            _ => return Err("invalid direct auction delivery flag"),
        }
        self.check_frontier()
    }

    fn settle_at_height(
        &mut self,
        tx: Transaction,
        split: SplitLease,
        minimum_height: u32,
    ) -> Result<()> {
        self.require_predecessor_pair(&tx)?;
        if tx.locktime != minimum_height - 1
            || tx.inputs[0].sequence != NONFINAL_SEQUENCE
            || tx.inputs[1].sequence != NONFINAL_SEQUENCE
        {
            return Err("fixed delivery locktime or paired sequences differ");
        }
        let fields = split.lease_fields(&tx.outputs[0], &self.round)?;
        if fields[33..53] != self.owner
            || fields[53..85] != self.zone
            || fields[85..89] != INITIAL_CREDITS
        {
            return Err("fixed delivery differs from the selected winner, Zone or Lease credits");
        }
        self.lease_txid = tx.txid;
        Ok(())
    }

}

struct Pair {
    owner: [u8; 20],
    zone: Hash,
    quote: u64,
    weight_hash: Hash,
    weight_total: u64,
}

pub(crate) struct Input {
    pub(crate) point: Outpoint,
    pub(crate) sequence: u32,
}

pub(crate) struct Output {
    pub(crate) amount: u64,
    pub(crate) lock: Vec<u8>,
}

impl Output {
    /// Double SHA256 of the exact canonical Bitcoin output wire encoding.
    pub(crate) fn wire_hash(&self) -> Hash {
        let mut bytes = Vec::with_capacity(17 + self.lock.len());
        bytes.extend_from_slice(&self.amount.to_le_bytes());
        match self.lock.len() {
            length @ 0..=252 => bytes.push(length as u8),
            length @ 253..=65_535 => {
                bytes.push(253);
                bytes.extend_from_slice(&(length as u16).to_le_bytes());
            }
            length => {
                // Transaction::read bounds output scripts by MAX_TX_BYTES.
                bytes.push(254);
                bytes.extend_from_slice(&(length as u32).to_le_bytes());
            }
        }
        bytes.extend_from_slice(&self.lock);
        hash(&hash(&bytes))
    }
}

pub(crate) struct Transaction {
    pub(crate) txid: Hash,
    pub(crate) inputs: Vec<Input>,
    pub(crate) outputs: Vec<Output>,
    pub(crate) locktime: u32,
}

impl Transaction {
    pub(crate) fn read(
        input: &mut impl Read,
        input_count: usize,
        output_limit: usize,
    ) -> Result<Self> {
        let size = u32::from_le_bytes(array(input)?) as usize;
        if !(60..=MAX_TX_BYTES).contains(&size) {
            return Err("direct auction transaction frame exceeds its byte limits");
        }
        let mut frame = input.take(size as u64);
        let mut raw = HashingRead::from_frame(&mut frame);
        if u32::from_le_bytes(array(&mut raw)?) != 2
            || compact_size(&mut raw)? != input_count as u64
        {
            return Err("unexpected direct auction transaction version or input count");
        }
        let mut inputs = Vec::<Input>::with_capacity(input_count);
        for _ in 0..input_count {
            let prevout: Outpoint = array(&mut raw)?;
            if prevout[..32] == [0; 32] || inputs.iter().any(|input| input.point == prevout) {
                return Err("direct auction inputs must be distinct actual outpoints");
            }
            let script_len = compact_size(&mut raw)?;
            skip(&mut raw, script_len)?;
            let sequence = u32::from_le_bytes(array(&mut raw)?);
            inputs.push(Input {
                point: prevout,
                sequence,
            });
        }

        let count = compact_size(&mut raw)?;
        if !(1..=output_limit as u64).contains(&count) {
            return Err("unexpected direct auction output count");
        }
        let mut outputs = Vec::with_capacity(count as usize);
        let mut total = 0;
        for _ in 0..count {
            let amount = u64::from_le_bytes(array(&mut raw)?);
            if amount > MAX_MONEY - total {
                return Err("direct auction output total exceeds native money range");
            }
            total += amount;
            let script_len = compact_size(&mut raw)?;
            if !(1..=size as u64).contains(&script_len) {
                return Err("unexpected direct auction output script size");
            }
            let mut lock = vec![0; script_len as usize];
            raw.read_exact(&mut lock)
                .map_err(|_| "truncated direct auction output script")?;
            outputs.push(Output { amount, lock });
        }
        let locktime = u32::from_le_bytes(array(&mut raw)?);
        let txid = raw.txid();
        if frame.limit() != 0 {
            return Err("direct auction transaction frame has trailing bytes");
        }
        Ok(Self {
            txid,
            inputs,
            outputs,
            locktime,
        })
    }
}

pub(crate) fn hash(bytes: &[u8]) -> Hash {
    Sha::hash_bytes(bytes).as_bytes().try_into().unwrap()
}

pub(crate) fn point(txid: &Hash, index: u32) -> Outpoint {
    let mut point = [0; 36];
    point[..32].copy_from_slice(txid);
    point[32..].copy_from_slice(&index.to_le_bytes());
    point
}

fn checked_lock<'a>(
    output: &'a Output,
    length: u8,
    role: u8,
    lock_hash: &Hash,
) -> Result<&'a [u8]> {
    let end = 2 + usize::from(length);
    if output.lock.len() <= end + 1
        || output.lock[..3] != [0x4c, length, role]
        || output.lock[end] != 0xab
        || hash(&output.lock[end + 1..]) != *lock_hash
    {
        return Err("unexpected approved direct auction covenant lock");
    }
    Ok(&output.lock[2..end])
}

pub(crate) fn checked_direct_free(output: &Output, code_sha256: &Hash) -> Result<()> {
    if output.amount != RESERVE
        || checked_lock(output, BASE_STATE_BYTES, 2, code_sha256)?[1..] != [0; 96]
    {
        return Err("allocation does not spend the approved Root into the exact Free");
    }
    Ok(())
}

fn check_lease_fields<'a>(output: &Output, fields: &'a [u8], round: &Hash) -> Result<&'a [u8]> {
    if output.amount != RESERVE || fields[1..33] != *round || fields[89..97] != [0; 8] {
        return Err("Lease successor differs from the authenticated generation or reserve");
    }
    Ok(fields)
}

pub(crate) fn p2pkh_owner(lock: &[u8]) -> Option<&[u8; 20]> {
    match lock {
        [0x76, 0xa9, 0x14, owner @ .., 0x88, 0xac] => owner.try_into().ok(),
        _ => None,
    }
}

fn payments(tx: &Transaction, quote: u64) -> Result<()> {
    let mut total = 0;
    for output in &tx.outputs[2..] {
        if output.amount == 0 || p2pkh_owner(&output.lock).is_none() {
            return Err("direct auction payments must be positive canonical wallet outputs");
        }
        total += output.amount;
    }
    if total != quote {
        return Err("actual direct auction payments do not add up to the full quote");
    }
    Ok(())
}

pub(crate) fn check_exit_height(height: u32) -> Result<()> {
    if !(2..HEIGHT_LIMIT).contains(&height) {
        return Err("expected a valid absolute EXIT height");
    }
    Ok(())
}

pub(crate) fn finish_witness(mut input: Take<impl Read>) -> Result<()> {
    if input.limit() == 0
        || input
            .read(&mut [0])
            .map_err(|_| "could not read direct auction witness")?
            != 0
    {
        return Err("direct auction witness exceeds its bounds or has trailing bytes");
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    const CODE: &[u8] = &[0x51];
    const OPEN_SLOT: u32 = 6;
    const OWNER: [u8; 20] = [6; 20];
    const IMAGE: Hash = [1; 32];

    fn previous(quote: u64) -> State {
        let mut context = [0; CONTEXT_BYTES];
        context[64..96].copy_from_slice(&hash(CODE));
        context[96..132].copy_from_slice(&point(&[2; 32], 0));
        context[132..140].copy_from_slice(&quote.to_le_bytes());
        let mut state = State::new_context(IMAGE, context).unwrap();
        state.open_txid = [3; 32];
        state.auction_tip_txid = state.open_txid;
        state.round = [4; 32];
        state.owner = OWNER;
        state.quote = quote;
        state
    }

    fn wallet_lock(owner: [u8; 20]) -> Vec<u8> {
        [&[0x76, 0xa9, 0x14][..], &owner, &[0x88, 0xac]].concat()
    }

    fn bid(state: &State, quote: u64) -> Transaction {
        let mut lock = vec![0x4c, AUCTION_STATE_BYTES, 0];
        lock.extend_from_slice(&state.round);
        lock.extend_from_slice(&[7; 20]);
        lock.extend_from_slice(&state.zone);
        lock.extend_from_slice(&quote.to_le_bytes());
        lock.extend_from_slice(&OPEN_SLOT.to_le_bytes());
        lock.extend_from_slice(&[0; 32]);
        lock.extend_from_slice(&quote.to_le_bytes());
        lock.push(0xab);
        lock.extend_from_slice(CODE);
        let mut auction_lock = lock.clone();
        auction_lock[2] = 1;
        let inputs = [
            point(&state.auction_tip_txid, 0),
            point(&state.auction_tip_txid, 1),
            point(&[8; 32], 0),
        ]
        .into_iter()
        .map(|point| Input {
            point,
            sequence: FINAL_SEQUENCE,
        })
        .collect();
        let outputs = [
            (RESERVE - 1, lock),
            (1, auction_lock),
            (state.quote, wallet_lock(state.owner)),
            (quote - state.quote, wallet_lock([9; 20])),
        ]
        .into_iter()
        .map(|(amount, lock)| Output { amount, lock })
        .collect();
        Transaction {
            txid: [5; 32],
            inputs,
            outputs,
            locktime: 0,
        }
    }

    #[test]
    fn accepts_the_minimum_or_higher_and_rounds_up_to_whole_satoshis() {
        for (current, quote, accepted) in [
            (67_200, 71_399, false),
            (67_200, 71_400, true),
            (67_200, 73_000, true),
            (71_400, 75_862, false),
            (71_400, 75_863, true),
        ] {
            let mut state = previous(current);
            assert_eq!(
                state.bid(bid(&state, quote), OPEN_SLOT).is_ok(),
                accepted,
                "{current} → {quote}"
            );
            assert_eq!(state.quote, if accepted { quote } else { current });
        }
    }

    #[test]
    fn recursive_checkpoint_must_use_the_approved_image() {
        let checkpoint = State::from_fixed_delivery_journal(&previous(67_200).journal()).unwrap();
        assert!(checkpoint.check_checkpoint(IMAGE).is_ok());
        assert!(checkpoint.check_checkpoint([0x16; 32]).is_err());
    }

    #[test]
    fn frame_limit_covers_the_full_valid_quote_ladder() {
        let count = |floor: u64| {
            std::iter::successors(Some(floor), |quote| Some(quote + quote.div_ceil(16)))
                .take_while(|quote| *quote <= MAX_MONEY - RESERVE)
                .count()
                - 1
        };
        assert_eq!(count(1), MAX_BIDS);
        assert_eq!(count(67_200), 398);
    }
}
