//! Single-writer historical index. One atomic manifest + original BEEF per txid.
use super::*;
use std::{collections::BTreeMap, fs, io::Write, path::PathBuf};
use AdmissionError::{Invalid, Unavailable};

type Selections = BTreeMap<String, Vec<u32>>;
const MAX_META: usize = 256 * 1024;
pub(super) struct Index {
    pub directory: PathBuf,
    pub verifier: Arc<dyn ConfirmationVerifier>,
}
fn display(id: [u8; 32]) -> String {
    id.iter().map(|b| format!("{b:02x}")).collect()
}
impl Index {
    fn load(&self, key: &str) -> Result<Option<(Selections, Vec<u8>)>, AdmissionError> {
        if key.len() != 64
            || !key
                .bytes()
                .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
        {
            return Err(Invalid);
        }
        let f = match fs::File::open(self.directory.join(key)) {
            Ok(f) => f,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
            Err(_) => return Err(Unavailable),
        };
        let mut buf = Vec::new();
        f.take((MAX_META + 1048578) as u64)
            .read_to_end(&mut buf)
            .map_err(|_| Unavailable)?;
        let n = buf.iter().position(|&b| b == b'\n').ok_or(Invalid)?;
        if n > MAX_META || buf.len() - n - 1 > 1048576 {
            return Err(Invalid);
        }
        let topics = serde_json::from_slice(&buf[..n]).map_err(|_| Invalid)?;
        Ok(Some((topics, buf.split_off(n + 1))))
    }
    pub fn commit(
        &self,
        subject: &Confirmed,
        beef: &[u8],
        selected: Selections,
    ) -> Result<(), AdmissionError> {
        let key = display(subject.txid);
        let mut entries = match self.load(&key)? {
            Some((entries, existing)) if existing == beef => entries,
            Some(_) => return Err(Invalid),
            None => Selections::new(),
        };
        for (topic, indices) in selected {
            if entries.get(&topic).is_some_and(|v| v != &indices) {
                return Err(Invalid);
            }
            entries.insert(topic, indices);
        }
        let meta = serde_json::to_vec(&entries).map_err(|_| Invalid)?;
        if meta.len() > MAX_META {
            return Err(Invalid);
        }
        let path = self.directory.join(key);
        let tmp = path.with_extension("partial");
        let mut file = fs::OpenOptions::new()
            .create_new(true)
            .write(true)
            .open(&tmp)
            .map_err(|_| Unavailable)?;
        let result = (|| -> std::io::Result<()> {
            file.write_all(&meta)?;
            file.write_all(b"\n")?;
            file.write_all(beef)?;
            file.sync_all()?;
            fs::rename(&tmp, &path)?;
            fs::File::open(&self.directory)?.sync_all()
        })();
        if result.is_err() {
            let _ = fs::remove_file(tmp);
        }
        result.map_err(|_| Unavailable)
    }
    pub fn lookup(
        &self,
        manager: &dyn TopicManager,
        key: &str,
        vout: u32,
    ) -> Result<Option<Vec<u8>>, AdmissionError> {
        let Some((entries, bytes)) = self.load(key)? else {
            return Ok(None);
        };
        let Some(saved) = entries.get(manager.topic()) else {
            return Ok(None);
        };
        if !saved.contains(&vout) {
            return Ok(None);
        }
        let subject = self.verifier.verify(&bytes)?;
        let mut allowed = manager.select(&subject)?;
        allowed.sort_unstable();
        if display(subject.txid) != key
            || vout as usize >= subject.amounts.len()
            || &allowed != saved
        {
            return Err(Invalid);
        }
        Ok(Some(bytes))
    }
}

/// Explicit test policy. A real application defines its own selector.
pub struct Archive {
    pub topic: &'static str,
    pub service: &'static str,
    pub select_outputs: fn(&Confirmed) -> Vec<u32>,
}
impl TopicManager for Archive {
    fn topic(&self) -> &'static str {
        self.topic
    }
    fn select(&self, subject: &Confirmed) -> Result<Vec<u32>, AdmissionError> {
        Ok((self.select_outputs)(subject))
    }
}
impl LookupService for Archive {
    fn service(&self) -> &'static str {
        self.service
    }
    fn lookup(&self, q: &Value) -> Result<Answer, LookupError> {
        let key = q["txid"].as_str().ok_or(LookupError::Invalid)?;
        if key.len() != 64
            || !key
                .bytes()
                .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
        {
            return Err(LookupError::Invalid);
        }
        let vout = q["outputIndex"]
            .as_u64()
            .and_then(|v| u32::try_from(v).ok())
            .ok_or(LookupError::Invalid)?;
        Ok(Answer::Outpoint(key.into(), vout))
    }
}

mod anchors;
pub use anchors::{Anchor, AnchorPeer, LocalPeer, TopicBlock};
