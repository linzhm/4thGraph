//! BRC-136 local admitted sets. Rebuild from the durable single-writer index.
//! No empty-block coverage is inferred from a missing admission.
use super::*;
use sha2::{Digest, Sha256};

type Hash = [u8; 32];
#[derive(Debug, Clone, PartialEq, Eq)]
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
    /// Missing keys are unknown.
    pub fn topic_blocks(
        &self,
        topic: &str,
        genesis: u32,
    ) -> Result<BTreeMap<u32, TopicBlock>, AdmissionError> {
        self.host.topic_blocks(topic, genesis)
    }
}
impl Host {
    fn topic_blocks(
        &self,
        topic: &str,
        genesis: u32,
    ) -> Result<BTreeMap<u32, TopicBlock>, AdmissionError> {
        let manager = self.topics.get(topic).ok_or(Invalid)?;
        let index = self.index.as_ref().ok_or(AdmissionError::Disabled)?;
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

/// In-process BRC-136 request/response pairs only. No invented wire encoding.
pub struct LocalPeer<'a> {
    pub server: &'a LocalServer,
    pub genesis: u32,
}
pub struct Anchor {
    pub topic: String,
    pub height: u32,
    pub hash: Hash,
    pub basm: Hash,
    pub tac: Hash,
    pub count: usize,
}
pub trait AnchorPeer {
    fn genesis(&self) -> u32;
    fn tip_anchor_request(&self, topic: &str) -> Result<(String, u32, Hash), AdmissionError>;
    fn height_range_request(
        &self,
        topic: &str,
        low: u32,
        high: u32,
    ) -> Result<Vec<Anchor>, AdmissionError>;
    fn admitted_list_request(
        &self,
        topic: &str,
        h: u32,
    ) -> Result<Vec<(u32, Hash)>, AdmissionError>;
}
impl AnchorPeer for LocalPeer<'_> {
    fn genesis(&self) -> u32 {
        self.genesis
    }
    fn tip_anchor_request(&self, topic: &str) -> Result<(String, u32, Hash), AdmissionError> {
        let blocks = self.server.topic_blocks(topic, self.genesis)?;
        let (h, b) = blocks.last_key_value().ok_or(Unavailable)?;
        Ok((topic.into(), *h, b.tac.ok_or(Unavailable)?))
    }
    fn height_range_request(
        &self,
        topic: &str,
        low: u32,
        high: u32,
    ) -> Result<Vec<Anchor>, AdmissionError> {
        if high < low || high - low >= 1024 {
            return Err(Invalid);
        }
        let blocks = self.server.topic_blocks(topic, self.genesis)?;
        (low..=high)
            .map(|h| {
                let b = blocks.get(&h).ok_or(Unavailable)?;
                Ok(Anchor {
                    topic: b.topic.clone(),
                    height: h,
                    hash: b.block_hash,
                    basm: b.basm_root,
                    tac: b.tac.ok_or(Unavailable)?,
                    count: b.admitted.len(),
                })
            })
            .collect()
    }
    fn admitted_list_request(
        &self,
        topic: &str,
        h: u32,
    ) -> Result<Vec<(u32, Hash)>, AdmissionError> {
        let b = self
            .server
            .topic_blocks(topic, self.genesis)?
            .remove(&h)
            .ok_or(Unavailable)?;
        Ok(b.admitted.into_iter().collect())
    }
}
impl LocalServer {
    /// One missing tip tx with zero or one already verified prefix block. Return the newly admitted
    /// txid, or None on matching tips. Evidence transport is supplied locally.
    pub fn reconcile_one(
        &self,
        topic: &str,
        genesis: u32,
        peer: &dyn AnchorPeer,
        fetch: impl FnOnce(Hash) -> Result<Vec<u8>, AdmissionError>,
    ) -> Result<Option<Hash>, AdmissionError> {
        let mut once = Some(fetch);
        let added = self.reconcile_bounded(topic, genesis, peer, 1, |id| {
            once.take().ok_or(Unavailable)?(id)
        })?;
        Ok(added.into_iter().next())
    }

    /// Resume one continuous three-height window. Each successful height is
    /// durable before requesting the next. Errors retain only verified progress.
    pub fn reconcile_tail(
        &self,
        topic: &str,
        genesis: u32,
        peer: &dyn AnchorPeer,
        fetch: impl FnMut(Hash) -> Result<Vec<u8>, AdmissionError>,
    ) -> Result<Vec<Hash>, AdmissionError> {
        self.reconcile_bounded(topic, genesis, peer, 2, fetch)
    }

    fn reconcile_bounded(
        &self,
        topic: &str,
        genesis: u32,
        peer: &dyn AnchorPeer,
        max_missing: u32,
        mut fetch: impl FnMut(Hash) -> Result<Vec<u8>, AdmissionError>,
    ) -> Result<Vec<Hash>, AdmissionError> {
        let mut local = self.topic_blocks(topic, genesis)?;
        let (name, end, tip) = peer.tip_anchor_request(topic)?;
        let span = end.checked_sub(genesis).ok_or(Unavailable)?;
        if name != topic
            || peer.genesis() != genesis
            || span > max_missing
            || (span > 0 && !local.contains_key(&genesis))
            || local.values().any(|b| b.height > end || b.tac.is_none())
        {
            return Err(Unavailable);
        }
        if local.get(&end).and_then(|b| b.tac) == Some(tip) {
            return Ok(vec![]);
        }
        let anchors = peer.height_range_request(topic, genesis, end)?;
        if anchors.len() != span as usize + 1 {
            return Err(Invalid);
        }
        // Validate the advertised chain and every existing prefix coordinate
        // before fetching anything. Unknown heights never extend progress.
        let mut prev = [0; 32];
        for (h, a) in (genesis..=end).zip(&anchors) {
            prev = double(&[prev, reverse(a.hash), reverse(a.basm)].concat());
            if a.topic != topic || a.height != h || a.count == 0 || reverse(prev) != a.tac {
                return Err(Invalid);
            }
            if let Some(b) = local.get(&h) {
                if a.hash != b.block_hash
                    || (h < end
                        && (b.tac != Some(a.tac)
                            || a.count != b.admitted.len()
                            || a.basm != b.basm_root))
                {
                    return Err(Invalid);
                }
            }
        }
        if reverse(prev) != tip {
            return Err(Invalid);
        }
        let mut added = Vec::new();
        for anchor in anchors {
            let h = anchor.height;
            if local.get(&h).and_then(|b| b.tac) == Some(anchor.tac) {
                continue;
            }
            let mut expected = local.clone();
            let tac = anchor.tac;
            let list = peer.admitted_list_request(topic, h)?;
            if list.len() != anchor.count
                || list.is_empty()
                || list.windows(2).any(|p| p[0].0 >= p[1].0)
            {
                return Err(Invalid);
            }
            let candidate = TopicBlock {
                topic: topic.into(),
                height: h,
                block_hash: anchor.hash,
                admitted: list.into_iter().collect(),
                basm_root: [0; 32],
                tac: None,
            };
            expected.insert(h, candidate);
            finish(&mut expected, genesis);
            let b = &expected[&h];
            if b.tac != Some(tac) || b.basm_root != anchor.basm {
                return Err(Invalid);
            }
            let mut missing = b.admitted.clone();
            if let Some(ours) = local.get(&h) {
                if ours.block_hash != anchor.hash {
                    return Err(Invalid);
                }
                for (pos, id) in &ours.admitted {
                    if missing.remove(pos) != Some(*id) {
                        return Err(Invalid);
                    }
                }
            }
            if missing.len() != 1 {
                return Err(Unavailable);
            }
            let (pos, id) = missing.pop_first().ok_or(Invalid)?;
            let raw = fetch(id)?;
            if raw.len() > 1048576 || !raw.starts_with(&[1, 0, 0xbe, 0xef]) {
                return Err(Invalid);
            }
            let index = self.host.index.as_ref().ok_or(AdmissionError::Disabled)?;
            let tx = index.verifier.verify(&raw)?;
            if (tx.height, tx.block_hash, tx.position, tx.txid) != (h, anchor.hash, pos, id) {
                return Err(Invalid);
            }
            let selected = super::super::select_outputs(
                self.host.topics.get(topic).ok_or(Invalid)?.as_ref(),
                &tx,
            )?;
            if selected.is_empty() {
                return Err(Invalid);
            }
            index.commit(&tx, &raw, BTreeMap::from([(topic.into(), selected)]))?;
            if self.topic_blocks(topic, genesis)? != expected {
                return Err(Invalid);
            }
            local = expected;
            added.push(id);
        }
        Ok(added)
    }
}

impl Host {
    pub(crate) fn basm_response(
        &self,
        path: &str,
        topic: &str,
        start: u32,
        q: &Value,
    ) -> Result<Value, u16> {
        let fields = q.as_object().ok_or(400u16)?;
        let height = |k: &str| {
            q[k].as_u64()
                .and_then(|v| u32::try_from(v).ok())
                .ok_or(400u16)
        };
        if matches!(
            path,
            "/requestCompoundMerklePath" | "/requestRawTransactions"
        ) {
            if !self.evidence_topics.contains(topic) {
                return Err(404);
            }
            let proof = path == "/requestCompoundMerklePath";
            if fields.len() != if proof { 2 } else { 1 } {
                return Err(400);
            }
            let ids = q["txids"].as_array().ok_or(400u16)?;
            let [id] = ids.as_slice() else {
                return Err(400);
            };
            let key = id.as_str().ok_or(400u16)?;
            if key.len() != 64
                || !key
                    .bytes()
                    .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
            {
                return Err(400);
            }
            let requested = if proof {
                Some(height("blockHeight")?)
            } else {
                None
            };
            let index = self.index.as_ref().ok_or(503u16)?;
            let entry = index.load(key).map_err(|_| 503u16)?;
            let Some((manifest, bytes)) = entry.filter(|(m, _)| m.contains_key(topic)) else {
                return if proof {
                    Err(404)
                } else {
                    Ok(json!({"transactions":[],"missing":[key]}))
                };
            };
            let tx = index.verifier.verify(&bytes).map_err(|_| 503u16)?;
            let outputs =
                super::super::select_outputs(self.topics.get(topic).ok_or(404u16)?.as_ref(), &tx)
                    .map_err(|_| 503u16)?;
            if outputs.is_empty()
                || manifest.get(topic) != Some(&outputs)
                || display(tx.txid) != key
                || tx.height < start
            {
                return Err(503);
            }
            let e = tx.evidence.ok_or(503u16)?;
            if reverse(double(&e.raw)) != tx.txid || e.bump.is_empty() {
                return Err(503);
            }
            let hex = |bytes: &[u8]| {
                use std::fmt::Write;
                let mut out = String::with_capacity(bytes.len() * 2);
                for v in bytes {
                    write!(out, "{v:02x}").unwrap()
                }
                out
            };
            if let Some(h) = requested {
                if h != tx.height {
                    return Err(404);
                }
                return Ok(
                    json!({"topic":topic,"blockHeight":h,"txids":[key],"merklePath":hex(&e.bump)}),
                );
            }
            return Ok(json!({"transactions":[{"txid":key,"rawTx":hex(&e.raw)}],"missing":[]}));
        }
        let blocks = self.topic_blocks(topic, start).map_err(|_| 503u16)?;
        let anchor = |b: &TopicBlock| -> Result<Value, u16> {
            Ok(
                json!({"topic":topic,"blockHeight":b.height,"blockHash":display(b.block_hash),
            "basmRoot":display(b.basm_root),"admittedCount":b.admitted.len(),"tac":display(b.tac.ok_or(503u16)?)}),
            )
        };
        match path {
            "/requestTopicAnchorTip" if fields.is_empty() => match blocks.last_key_value() {
                None => Ok(json!({"topic":topic,"blockHeight":-1,"tac":display([0;32])})),
                Some((_, b)) => anchor(b),
            },
            "/requestTopicAnchorRange" if fields.len() == 2 => {
                let (lo, hi) = (height("fromHeight")?, height("toHeight")?);
                if hi < lo || hi - lo >= 1024 {
                    return Err(400);
                }
                let anchors = (lo..=hi)
                    .map(|h| anchor(blocks.get(&h).ok_or(503u16)?))
                    .collect::<Result<Vec<_>, u16>>()?;
                Ok(json!({"topic":topic,"anchors":anchors}))
            }
            "/requestAdmittedList"
                if fields
                    .keys()
                    .all(|k| matches!(k.as_str(), "blockHeight" | "blockHash")) =>
            {
                let h = height("blockHeight")?;
                let b = blocks.get(&h).ok_or(503u16)?;
                let hash = display(b.block_hash);
                if let Some(value) = q.get("blockHash") {
                    let supplied = value.as_str().ok_or(400u16)?;
                    if supplied.len() != 64 || !supplied.bytes().all(|c| c.is_ascii_hexdigit()) {
                        return Err(400);
                    }
                    if !supplied.eq_ignore_ascii_case(&hash) {
                        return Err(409);
                    }
                }
                let rows = b
                    .admitted
                    .iter()
                    .map(|(i, id)| json!({"txid":display(*id),"blockIndex":i}))
                    .collect::<Vec<_>>();
                Ok(json!({"topic":topic,"blockHeight":h,"blockHash":hash,"admitted":rows}))
            }
            _ => Err(400),
        }
    }
}
