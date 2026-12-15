//! Local read-only BRC-24 JSON host. No transaction admission or discovery.
use serde_json::{json, Value};
use std::{collections::HashMap, io::Read, net::SocketAddr, sync::Arc, time::Duration};
use tiny_http::{Header, Method, Request, Response, Server};

pub trait TopicManager: Send + Sync {
    fn topic(&self) -> &'static str;
}
pub trait LookupService: Send + Sync {
    fn service(&self) -> &'static str;
    fn lookup(&self, query: &Value) -> Result<Answer, LookupError>;
}
pub enum Answer {
    Freeform(Value),
    NoOutputs,
}
pub enum LookupError {
    Invalid,
    Unavailable,
}

#[derive(Default)]
pub struct Host {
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
    fn dispatch(&self, req: &mut Request) -> Result<Value, u16> {
        if req.url() == "/submit" {
            return Err(501);
        }
        if req.url() != "/lookup" {
            return Err(404);
        }
        if req.method() != &Method::Post {
            return Err(405);
        }
        if !req.headers().iter().any(|h| {
            h.field.equiv("Content-Type")
                && h.value
                    .as_str()
                    .split(';')
                    .next()
                    .unwrap_or("")
                    .trim()
                    .eq_ignore_ascii_case("application/json")
        }) {
            return Err(415);
        }
        const MAX: usize = 65536;
        if req.body_length().is_some_and(|n| n > MAX) {
            return Err(413);
        }
        let mut buf = Vec::new();
        req.as_reader()
            .take((MAX + 1) as u64)
            .read_to_end(&mut buf)
            .map_err(|_| 400u16)?;
        if buf.len() > MAX {
            return Err(413);
        }
        let q: Value = serde_json::from_slice(&buf).map_err(|_| 400u16)?;
        let service = self
            .services
            .get(q["service"].as_str().ok_or(400u16)?)
            .ok_or(400u16)?;
        match service.lookup(q.get("query").ok_or(400u16)?) {
            Ok(Answer::Freeform(result)) => Ok(json!({"type":"freeform","result":result})),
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
