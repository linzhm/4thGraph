//! BRC-136 local admitted sets. Rebuild from the durable single-writer index.
//! No empty-block coverage is inferred from a missing admission.
use super::*;
use sha2::{Digest, Sha256};

type Hash = [u8; 32];
#[derive(Debug, PartialEq, Eq)]
pub struct TopicBlock {
    pub topic: String,
    pub height: u32,
    /// All public hashes are in display order.
    pub block_hash: Hash,
    pub admitted: BTreeMap<u32, Hash>,
    pub basm_root: Hash,
    pub tac: Option<Hash>,
}
fn reverse(mut h: Hash) -> Hash {
    h.reverse();
    h
}
fn double(data: &[u8]) -> Hash {
    Sha256::digest(Sha256::digest(data)).into()
}
fn root(mut layer: Vec<Hash>) -> Hash {
    while layer.len() > 1 {
        layer = layer
            .chunks(2)
            .map(|p| double(&[p[0], *p.last().unwrap()].concat()))
            .collect()
    }
    layer.first().copied().unwrap_or_default()
}
fn finish(blocks: &mut BTreeMap<u32, TopicBlock>, genesis: u32) {
    let mut next = Some(genesis);
    let mut prev = [0; 32];
    for b in blocks.values_mut() {
        let r = root(b.admitted.values().copied().map(reverse).collect());
        b.basm_root = reverse(r);
        b.tac = None;
        if next == Some(b.height) {
            prev = double(&[prev, reverse(b.block_hash), r].concat());
            b.tac = Some(reverse(prev));
            next = b.height.checked_add(1);
        }
    }
}

impl LocalServer {
    /// Genesis is the installed topic start, never inferred from first receipt.
    /// Missing keys are unknown. No network route exposes this local snapshot.
    pub fn topic_blocks(
        &self,
        topic: &str,
        genesis: u32,
    ) -> Result<BTreeMap<u32, TopicBlock>, AdmissionError> {
        let manager = self.host.topics.get(topic).ok_or(Invalid)?;
        let index = self.host.index.as_ref().ok_or(AdmissionError::Disabled)?;
        let mut blocks = BTreeMap::new();
        for entry in fs::read_dir(&index.directory).map_err(|_| Unavailable)? {
            let key = entry
                .map_err(|_| Unavailable)?
                .file_name()
                .into_string()
                .map_err(|_| Invalid)?;
            if key.ends_with(".partial") {
                continue;
            }
            let (manifest, raw) = index.load(&key)?.ok_or(Unavailable)?;
            let Some(outputs) = manifest.get(topic) else {
                continue;
            };
            let tx = index.verifier.verify(&raw)?;
            let mut selected = manager.select(&tx)?;
            selected.sort_unstable();
            if display(tx.txid) != key
                || selected.is_empty()
                || &selected != outputs
                || selected.windows(2).any(|w| w[0] == w[1])
                || selected.iter().any(|&i| i as usize >= tx.amounts.len())
                || tx.height < genesis
            {
                return Err(Invalid);
            }
            let b = blocks.entry(tx.height).or_insert_with(|| TopicBlock {
                topic: topic.to_owned(),
                height: tx.height,
                block_hash: tx.block_hash,
                admitted: BTreeMap::new(),
                basm_root: [0; 32],
                tac: None,
            });
            if b.block_hash != tx.block_hash || b.admitted.insert(tx.position, tx.txid).is_some() {
                return Err(Invalid);
            }
        }
        finish(&mut blocks, genesis);
        Ok(blocks)
    }
}
#[test]
fn merkle_order_and_odd_leaf() {
    let (a, b, c) = ([3; 32], [1; 32], [2; 32]);
    assert_eq!(root(vec![]), [0; 32]);
    assert_eq!(
        root(vec![a, b, c]),
        double(&[double(&[a, b].concat()), double(&[c, c].concat())].concat())
    );
}
