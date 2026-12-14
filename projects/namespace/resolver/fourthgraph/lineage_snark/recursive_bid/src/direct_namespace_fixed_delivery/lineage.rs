//! Back-to-genesis edges for the existing split-credit Lease.
//!
//! The caller must authenticate the V8 delivery (including its approved
//! image, name, root and policy) and bind the terminal endpoint to a real
//! UTXO. Following exact txids back from that UTXO relies on native Script
//! acceptance of its ancestors. Parsing frames alone grants no authority.

use super::{Hash, State};
use crate::direct_auction_source::{point, Transaction, FINAL_SEQUENCE};
use crate::Result;

/// Preserve the entire issuance statement across every owner transition.
/// No deserialization from a caller-supplied endpoint or bare digest.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Lineage {
    delivery: State,
    outpoint: [u8; 36],
    output_hash: Hash,
}

fn transaction(mut frame: &[u8], inputs: usize, outputs: usize) -> Result<Transaction> {
    let tx = Transaction::read(&mut frame, inputs, outputs)?;
    if !frame.is_empty() {
        return Err("trailing Lease transaction frame");
    }
    Ok(tx)
}

impl Lineage {
    /// Reopen the exact SETTLE committed by the authenticated V8 journal.
    /// Frames are u32LE size followed by the complete native wire transaction.
    pub fn start(delivery: State, frame: &[u8]) -> Result<Self> {
        if !delivery.is_delivery() {
            return Err("expected a sealed V8 delivery");
        }
        let tx = transaction(frame, 3, 1)?;
        if tx.txid != delivery.current.auction.lease_txid {
            return Err("SETTLE differs from V8 delivery");
        }
        Self::head(delivery, tx)
    }

    fn head(delivery: State, tx: Transaction) -> Result<Self> {
        let output = &tx.outputs[0];
        delivery
            .split
            .lease_fields(output, &delivery.current.auction.round)?;
        if tx.outputs.iter().skip(1).any(|other| {
            delivery
                .split
                .lease_fields(other, &delivery.current.auction.round)
                .is_ok()
        }) {
            return Err("multiple Lease successors in one generation");
        }
        Ok(Self {
            delivery,
            outpoint: point(&tx.txid, 0),
            output_hash: output.wire_hash(),
        })
    }

    /// Input zero consumes the previous Lease. Output zero must continue its
    /// exact generation, reserve, code and Free commitment. A RELEASE ends
    /// this chain. P2PKH, action and payout checks belong to the native lock.
    pub fn advance(&self, frame: &[u8]) -> Result<Self> {
        let tx = transaction(frame, 2, 2)?;
        if tx.inputs[0].point != self.outpoint {
            return Err("Lease does not spend the current outpoint");
        }
        if tx.inputs[0].sequence != FINAL_SEQUENCE || tx.locktime != 0 {
            return Err("unexpected owner sequence or locktime");
        }
        Self::head(self.delivery, tx)
    }

    pub fn delivery(&self) -> &State {
        &self.delivery
    }

    /// Wire txid plus vout, and SHA256d of the entire serialized txout.
    pub fn endpoint(&self) -> ([u8; 36], Hash) {
        (self.outpoint, self.output_hash)
    }
}
