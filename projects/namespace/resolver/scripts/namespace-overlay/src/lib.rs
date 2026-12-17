//! Read-only Namespace module. The caller pins independent parent and child heads.
pub mod selected;
use bsv_overlay_host::{Answer, LookupError, LookupService, TopicManager};
use namespace_reference::{
    leased_zone::{verify, Head, Lookup, Proof},
    types::Id,
};
use serde_json::{json, Value};
use std::sync::Mutex;

type Pull = dyn Fn(&[Head; 2]) -> Option<Value> + Send + Sync;
pub struct Namespace {
    subscription: Option<Box<Pull>>,
    views: [[Head; 2]; 2],
    state: Mutex<State>,
}
#[derive(Default)]
struct State {
    pending: Option<usize>,
    view: usize,
    packet: Vec<u8>,
    cache: Option<(usize, Id, Value)>,
    counts: [usize; 2],
}
impl Namespace {
    pub fn new(views: [[Head; 2]; 2]) -> Self {
        for [parent, child] in &views {
            assert_eq!(parent.chain, Id([1; 32]));
            assert_eq!(parent.root.txid, Id([10; 32]));
            assert_eq!(parent.root.vout, 0);
            assert_eq!(child.root, views[0][1].root);
        }
        Self {
            subscription: None,
            views,
            state: Mutex::default(),
        }
    }
    /// Opt in for the fixture's single api.pay.mo A subscription.
    /// Only the local selector chooses the immutable pair of authenticated heads.
    pub fn subscribe(
        mut self,
        pull: impl Fn(&[Head; 2]) -> Option<Value> + Send + Sync + 'static,
    ) -> Self {
        self.subscription = Some(Box::new(pull));
        self
    }

    pub fn select(&self, index: usize, packet: &[u8]) {
        if self.begin_selection(index, packet) {
            self.refresh(index);
        }
    }

    /// Local fixture ingestion. Require the full independently pinned pair,
    /// never just a peer's advertised height or record root. Invalidate the
    /// old cache synchronously before dispatching any subscription I/O.
    pub fn ingest_snapshot(
        self: &std::sync::Arc<Self>,
        heads: &[Head; 2],
    ) -> Result<Option<std::thread::JoinHandle<()>>, &'static str> {
        let index = self
            .views
            .iter()
            .position(|v| v == heads)
            .ok_or("snapshot does not match configured heads")?;
        if !self.begin_selection(index, &[]) {
            return Ok(None);
        }
        let module = self.clone();
        Ok(Some(std::thread::spawn(move || module.refresh(index))))
    }

    fn begin_selection(&self, index: usize, packet: &[u8]) -> bool {
        let mut s = self.state.lock().unwrap();
        if s.view != index {
            s.cache = None;
        }
        s.view = index;
        s.packet = packet.to_vec();
        s.counts = [0, 0];
        if self.subscription.is_none()
            || !packet.is_empty()
            || s.cache.is_some()
            || s.pending == Some(index)
        {
            return false;
        }
        s.pending = Some(index);
        true
    }

    fn refresh(&self, index: usize) {
        let pull = self.subscription.as_ref().expect("configured subscription");
        // Requests may still read the selected state while I/O is pending.
        let heads = &self.views[index];
        let answer = pull(heads).and_then(|v| {
            if v["type"] != "freeform" {
                return None;
            }
            Self::verified(
                heads,
                serde_json::from_value(v["result"]["proof"].clone()).ok()?,
            )
        });
        let mut s = self.state.lock().unwrap();
        if s.pending == Some(index) {
            s.pending = None;
            if s.view == index && s.packet.is_empty() && s.cache.is_none() {
                s.cache = answer.map(|v| (index, heads[1].zone_root, v));
            }
        }
    }
    fn verified([parent, child]: &[Head; 2], proof: Proof) -> Option<Value> {
        match verify(parent, Some(child), "api.pay.mo", "A", &proof) {
            Ok(Lookup::Record { authority, value }) if authority == child => {
                Some(json!({"proof":proof,"value":value}))
            }
            _ => None,
        }
    }
    pub fn counts(&self) -> [usize; 2] {
        self.state.lock().unwrap().counts
    }
}
impl TopicManager for Namespace {
    fn topic(&self) -> &'static str {
        "tm_namespace"
    }
}
impl LookupService for Namespace {
    fn service(&self) -> &'static str {
        "ls_namespace"
    }
    fn lookup(&self, q: &Value) -> Result<Answer, LookupError> {
        let mut s = self.state.lock().map_err(|_| LookupError::Unavailable)?;
        s.counts[0] += 1;
        let [parent, child] = &self.views[s.view];
        if q["name"] != "api.pay.mo"
            || q["kind"] != "A"
            || q["height"] != parent.height
            || q["target"] != json!(parent.target)
        {
            return Err(LookupError::Invalid);
        }
        if q["operation"] == "lease" {
            return Ok(Answer::NoOutputs);
        }
        if q["operation"] != "record" {
            return Err(LookupError::Invalid);
        }
        if let Some((view, root, answer)) = &s.cache {
            if *view == s.view && *root == child.zone_root {
                return Ok(Answer::Freeform(answer.clone()));
            }
        }
        let n = s.packet.len();
        s.counts[1] += n;
        let proof: Proof =
            serde_json::from_slice(&s.packet).map_err(|_| LookupError::Unavailable)?;
        if let Some(answer) = Self::verified(&self.views[s.view], proof) {
            s.cache = Some((s.view, child.zone_root, answer.clone()));
            Ok(Answer::Freeform(answer))
        } else {
            Ok(Answer::Freeform(Value::Null))
        }
    }
}

/// BRC-62 V1 adapter to the project's existing confirmed-only verifier.
/// Construct once from receiver configuration, never from a request body.
pub struct PinnedBeef(pub namespace_reference::beef::AcceptedView);
impl bsv_overlay_host::ConfirmationVerifier for PinnedBeef {
    fn verify(
        &self,
        bytes: &[u8],
    ) -> Result<bsv_overlay_host::Confirmed, bsv_overlay_host::AdmissionError> {
        use bsv_overlay_host::AdmissionError::Invalid;
        use sha2::{Digest, Sha256};
        let (events, height, path) =
            namespace_reference::beef::verify_with_path(self.0.clone(), bytes, None)
                .map_err(|_| Invalid)?;
        // confirmed_transaction has already required at least one output.
        let raw =
            hex::decode(&events.last().ok_or(Invalid)?.transaction_hex).map_err(|_| Invalid)?;
        let mut id: [u8; 32] = Sha256::digest(Sha256::digest(&raw)).into();
        id.reverse();
        let amounts = namespace_reference::beef::output_values(&raw).map_err(|_| Invalid)?;
        let event = events.last().ok_or(Invalid)?;
        let mut block_hash = [0; 32];
        hex::decode_to_slice(&event.block_hash, &mut block_hash).map_err(|_| Invalid)?;
        Ok(bsv_overlay_host::Confirmed {
            txid: id,
            amounts,
            height,
            block_hash,
            position: event.position,
            evidence: Some(bsv_overlay_host::InclusionBytes {
                raw,
                bump: path.to_vec(),
            }),
        })
    }
}
