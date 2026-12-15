//! Loopback BRC-24 and optional single-topic confirmed BRC-22 subset.
pub mod archive;
use serde_json::{json, Value};
use std::{collections::HashMap, io::Read, net::SocketAddr, sync::Arc, time::Duration};
use tiny_http::{Header, Method, Request, Response, Server};

pub trait TopicManager: Send + Sync {
    fn topic(&self) -> &'static str;
    // Modules must explicitly opt in. This slice indexes output 0 only.
    fn admit_first(&self, _subject: &Confirmed<'_>) -> Result<(), AdmissionError> {
        Err(AdmissionError::Disabled)
    }
}
pub trait LookupService: Send + Sync {
    fn service(&self) -> &'static str;
    fn lookup(&self, query: &Value) -> Result<Answer, LookupError>;
}
pub enum AdmissionError {
    Disabled,
    Invalid,
    Unavailable,
}
pub struct Confirmed<'a> {
    txid: [u8; 32],
    beef: &'a [u8],
}
impl Confirmed<'_> {
    pub fn txid(&self) -> [u8; 32] {
        self.txid
    }
    pub fn beef(&self) -> &[u8] {
        self.beef
    }
}
/// Trusted installation boundary. Verify every inclusion under independently
/// pinned headers and return the final transaction's displayed-order digest.
/// Reject absent output zero, unconfirmed entries and unsupported encodings.
pub trait ConfirmationVerifier: Send + Sync {
    fn verify(&self, beef: &[u8]) -> Result<[u8; 32], AdmissionError>;
}
pub enum Answer {
    Archived(Vec<u8>),
    Freeform(Value),
    NoOutputs,
}
pub enum LookupError {
    Invalid,
    Unavailable,
}

#[derive(Default)]
pub struct Host {
    verifier: Option<Arc<dyn ConfirmationVerifier>>,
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
        self.topics.insert(t, module.clone());
        self.services.insert(s, module);
        Ok(())
    }
    pub fn confirmed_only(verifier: Arc<dyn ConfirmationVerifier>) -> Self {
        Self {
            verifier: Some(verifier),
            ..Self::default()
        }
    }
    fn dispatch(&self, req: &mut Request) -> Result<Value, u16> {
        let submit = match req.url() {
            "/submit" => true,
            "/lookup" => false,
            _ => return Err(404),
        };
        if req.method() != &Method::Post {
            return Err(405);
        }
        if submit && self.verifier.is_none() {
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
            let topic = unique("X-Topics").ok_or(400u16)?.trim();
            if !topic.starts_with("tm_")
                || topic.len() <= 3
                || topic.len() > 128
                || !topic
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'))
            {
                return Err(400);
            }
            Some(self.topics.get(topic).ok_or(400u16)?)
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
        if let Some(manager) = target {
            if !buf.starts_with(&[1, 0, 0xbe, 0xef]) {
                return Err(400);
            }
            let status = |e| match e {
                AdmissionError::Disabled => 501u16,
                AdmissionError::Invalid => 422,
                AdmissionError::Unavailable => 503,
            };
            let txid = self
                .verifier
                .as_ref()
                .ok_or(501u16)?
                .verify(&buf)
                .map_err(status)?;
            manager
                .admit_first(&Confirmed { txid, beef: &buf })
                .map_err(status)?;
            return Ok(
                json!({(manager.topic()):{"outputsToAdmit":[0],"coinsToRetain":[],"coinsRemoved":[]}}),
            );
        }
        let q: Value = serde_json::from_slice(&buf).map_err(|_| 400u16)?;
        let service = self
            .services
            .get(q["service"].as_str().ok_or(400u16)?)
            .ok_or(400u16)?;
        match service.lookup(q.get("query").ok_or(400u16)?) {
            Ok(Answer::Freeform(result)) => Ok(json!({"type":"freeform","result":result})),
            Ok(Answer::Archived(beef)) => {
                Ok(json!({"type":"output-list","outputs":[{"beef":beef,"outputIndex":0}]}))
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
