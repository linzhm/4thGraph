//! Loopback BRC-24 and optional multi-topic confirmed BRC-22 subset.
pub mod archive;
use serde_json::{json, Value};
use std::{collections::HashMap, io::Read, net::SocketAddr, sync::Arc, time::Duration};
use tiny_http::{Header, Method, Request, Response, Server};

pub trait TopicManager: Send + Sync {
    fn topic(&self) -> &'static str;
    /// Pure selection only. The host commits the entire batch.
    fn select(&self, _subject: &Confirmed) -> Result<Vec<u32>, AdmissionError> {
        Err(AdmissionError::Disabled)
    }
}
pub trait LookupService: Send + Sync {
    fn service(&self) -> &'static str;
    fn lookup(&self, query: &Value) -> Result<Answer, LookupError>;
}
#[derive(Debug)]
pub enum AdmissionError {
    Disabled,
    Invalid,
    Unavailable,
}
#[derive(Debug)]
pub struct InclusionBytes {
    pub raw: Vec<u8>,
    pub bump: Vec<u8>,
}
#[derive(Debug)]
pub struct Confirmed {
    pub evidence: Option<InclusionBytes>,
    pub height: u32,
    /// Display byte order, like txid.
    pub block_hash: [u8; 32],
    pub position: u32,
    pub txid: [u8; 32],
    pub amounts: Vec<u64>,
}
/// Trusted installation boundary. Verify every inclusion under independently
/// pinned headers and return the final transaction's displayed-order digest.
/// Reject absent output zero, unconfirmed entries and unsupported encodings.
pub trait ConfirmationVerifier: Send + Sync {
    fn verify(&self, beef: &[u8]) -> Result<Confirmed, AdmissionError>;
}
pub enum Answer {
    Outpoint(String, u32),
    Freeform(Value),
    NoOutputs,
}
pub enum LookupError {
    Invalid,
    Unavailable,
}

#[derive(Default)]
pub struct Host {
    evidence_topics: std::collections::HashSet<String>,
    basm: HashMap<String, u32>,
    index: Option<archive::Index>,
    owners: HashMap<&'static str, &'static str>,
    topics: HashMap<&'static str, Arc<dyn TopicManager>>,
    services: HashMap<&'static str, Arc<dyn LookupService>>,
}
impl Host {
    pub fn register<M: TopicManager + LookupService + 'static>(
        &mut self,
        module: Arc<M>,
    ) -> Result<(), &'static str> {
        let (t, s) = (module.topic(), module.service());
        if !t.starts_with("tm_")
            || !s.starts_with("ls_")
            || self.topics.contains_key(t)
            || self.services.contains_key(s)
        {
            return Err("invalid or duplicate module");
        }
        self.owners.insert(s, t);
        self.topics.insert(t, module.clone());
        self.services.insert(s, module);
        Ok(())
    }
    pub fn confirmed_only(
        verifier: Arc<dyn ConfirmationVerifier>,
        directory: std::path::PathBuf,
    ) -> Self {
        Self {
            index: Some(archive::Index {
                verifier,
                directory,
            }),
            ..Self::default()
        }
    }
    /// Explicit per-topic genesis. Ordinary lookup services stay disabled.
    pub fn enable_basm(&mut self, topic: &str, genesis: u32) -> Result<(), AdmissionError> {
        if self.index.is_none() || !self.topics.contains_key(topic) || self.basm.contains_key(topic)
        {
            return Err(AdmissionError::Invalid);
        }
        self.basm.insert(topic.to_owned(), genesis);
        Ok(())
    }
    /// Separately opt in to serving verified final transaction bytes.
    pub fn enable_basm_evidence(&mut self, topic: &str) -> Result<(), AdmissionError> {
        if !self.basm.contains_key(topic) {
            return Err(AdmissionError::Disabled);
        }
        self.evidence_topics.insert(topic.into());
        Ok(())
    }
    fn dispatch(&self, req: &mut Request) -> Result<Value, u16> {
        let submit = match req.url() {
            "/submit" => true,
            "/lookup"
            | "/requestTopicAnchorTip"
            | "/requestTopicAnchorRange"
            | "/requestAdmittedList"
            | "/requestCompoundMerklePath"
            | "/requestRawTransactions" => false,
            _ => return Err(404),
        };
        if req.method() != &Method::Post {
            return Err(405);
        }
        if submit && self.index.is_none() {
            return Err(501);
        }
        let unique = |key: &'static str| {
            let mut iter = req.headers().iter().filter(|h| h.field.equiv(key));
            let v = iter.next()?.value.as_str();
            iter.next().is_none().then_some(v)
        };
        let mime = if submit {
            "application/octet-stream"
        } else {
            "application/json"
        };
        if !unique("Content-Type").is_some_and(|v| {
            v.split(';')
                .next()
                .unwrap_or("")
                .trim()
                .eq_ignore_ascii_case(mime)
        }) || req.headers().iter().any(|h| {
            h.field.equiv("Content-Encoding") || h.field.equiv("X-Includes-Off-Chain-Values")
        }) {
            return Err(415);
        }
        let target = if submit {
            let mut targets = std::collections::BTreeMap::new();
            for name in unique("X-Topics").ok_or(400u16)?.split(',').map(str::trim) {
                if !name.starts_with("tm_")
                    || name.len() <= 3
                    || name.len() > 128
                    || targets.len() >= 16
                    || !name
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'))
                {
                    return Err(400);
                }
                let manager = self.topics.get(name).ok_or(400u16)?;
                if targets.insert(manager.topic(), manager).is_some() {
                    return Err(400);
                }
            }
            Some(targets)
        } else {
            None
        };
        let basm = if !submit && req.url() != "/lookup" {
            if self.basm.is_empty() {
                return Err(404);
            }
            let topic = unique("X-BSV-Topic").ok_or(400u16)?;
            Some((topic.to_string(), *self.basm.get(topic).ok_or(404u16)?))
        } else {
            None
        };
        let max = if submit { 1024 * 1024 } else { 65536 };
        if req.body_length().is_some_and(|n| n > max) {
            return Err(413);
        }
        let mut buf = Vec::new();
        req.as_reader()
            .take((max + 1) as u64)
            .read_to_end(&mut buf)
            .map_err(|_| 400u16)?;
        if buf.len() > max {
            return Err(413);
        }
        if let Some(managers) = target {
            if !buf.starts_with(&[1, 0, 0xbe, 0xef]) {
                return Err(400);
            }
            let status = |e| match e {
                AdmissionError::Disabled => 501u16,
                AdmissionError::Invalid => 422,
                AdmissionError::Unavailable => 503,
            };
            let index = self.index.as_ref().ok_or(501u16)?;
            let subject = index.verifier.verify(&buf).map_err(status)?;
            let mut selected = std::collections::BTreeMap::new();
            let mut response = json!({});
            for (topic, manager) in managers {
                let outputs = select_outputs(manager.as_ref(), &subject).map_err(status)?;
                response[topic] =
                    json!({"outputsToAdmit":outputs,"coinsToRetain":[],"coinsRemoved":[]});
                if !outputs.is_empty() {
                    selected.insert(topic.to_owned(), outputs);
                }
            }
            if !selected.is_empty() {
                index.commit(&subject, &buf, selected).map_err(status)?;
            }
            return Ok(response);
        }
        let q: Value = serde_json::from_slice(&buf).map_err(|_| 400u16)?;
        if let Some((topic, start)) = basm {
            return self.basm_response(req.url(), &topic, start, &q);
        }
        let service = self
            .services
            .get(q["service"].as_str().ok_or(400u16)?)
            .ok_or(400u16)?;
        match service.lookup(q.get("query").ok_or(400u16)?) {
            Ok(Answer::Freeform(result)) => Ok(json!({"type":"freeform","result":result})),
            Ok(Answer::Outpoint(key, vout)) => {
                let topic = self.owners[service.service()];
                let manager = &self.topics[topic];
                let found = self
                    .index
                    .as_ref()
                    .ok_or(503u16)?
                    .lookup(manager.as_ref(), &key, vout)
                    .map_err(|_| 503u16)?;
                Ok(match found {
                    Some(beef) => {
                        json!({"type":"output-list","outputs":[{"beef":beef,"outputIndex":vout}]})
                    }
                    None => json!({"type":"output-list","outputs":[]}),
                })
            }
            Ok(Answer::NoOutputs) => Ok(json!({"type":"output-list","outputs":[]})),
            Err(LookupError::Invalid) => Err(400),
            Err(LookupError::Unavailable) => Err(503),
        }
    }
    pub fn bind(self) -> std::io::Result<LocalServer> {
        let server = Server::http("127.0.0.1:0").map_err(std::io::Error::other)?;
        Ok(LocalServer { host: self, server })
    }
}
pub struct LocalServer {
    host: Host,
    server: Server,
}
impl LocalServer {
    pub fn address(&self) -> SocketAddr {
        self.server.server_addr().to_ip().unwrap()
    }
    pub fn serve_one(&self, wait: Duration) -> std::io::Result<bool> {
        let Some(mut req) = self.server.recv_timeout(wait)? else {
            return Ok(false);
        };
        let (code, body) = match self.host.dispatch(&mut req) {
            Ok(v) => (200, v),
            Err(code) => (code, json!({"error":"request not served"})),
        };
        req.respond(
            Response::from_string(body.to_string())
                .with_status_code(code)
                .with_header(Header::from_bytes("Content-Type", "application/json").unwrap())
                .with_header(Header::from_bytes("Cache-Control", "no-store").unwrap()),
        )?;
        Ok(true)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{io::Write, net::TcpStream, thread};
    #[test]
    fn rejects_submit_and_unknown_lookup() {
        let server = Host::default().bind().unwrap();
        for (path, code) in [("/submit", 501), ("/lookup", 400), ("/unknown", 404)] {
            let mut socket = TcpStream::connect(server.address()).unwrap();
            let client = thread::spawn(move || {
                write!(socket,"POST {path} HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: 2\r\n\r\n{{}}").unwrap();
                let mut reply = String::new();
                socket.read_to_string(&mut reply).unwrap();
                assert!(reply.starts_with(&format!("HTTP/1.1 {code} ")), "{reply}");
            });
            assert!(server.serve_one(Duration::from_secs(3)).unwrap());
            client.join().unwrap();
        }
    }
}

fn select_outputs(
    manager: &dyn TopicManager,
    subject: &Confirmed,
) -> Result<Vec<u32>, AdmissionError> {
    let mut outputs = manager.select(subject)?;
    outputs.sort_unstable();
    if outputs.iter().any(|&v| v as usize >= subject.amounts.len())
        || outputs.windows(2).any(|a| a[0] == a[1])
    {
        return Err(AdmissionError::Invalid);
    }
    Ok(outputs)
}
