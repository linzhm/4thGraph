//! A single read-only guest asset, shared with the loopback launcher.
use serde_json::{Value, json};

#[cfg(target_arch = "wasm32")]
mod wasi;

pub const PAGE: &str =
    include_str!("../../../projects/namespace/resolver/fourthgraph/namespace/auction.html");
const LIMIT: usize = 16 * 1024;

pub fn request(raw: &[u8]) -> (u16, Vec<u8>) {
    let asset = json!({"operation":"web-asset", "name":"index.html"});
    if raw.len() > LIMIT || serde_json::from_slice::<Value>(raw).ok() != Some(asset) {
        return (400, br#"{"error":{"code":"invalid_request"}}"#.to_vec());
    }
    let reply = serde_json::to_vec(&json!({"asset":PAGE})).unwrap();
    if reply.len() > LIMIT {
        return (500, br#"{"error":{"code":"asset_too_large"}}"#.to_vec());
    }
    (200, reply)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn guest_serves_only_the_project_page() {
        let (status, body) = request(br#"{"operation":"web-asset","name":"index.html"}"#);
        assert_eq!(status, 200);
        assert!(body.len() <= LIMIT);
        assert_eq!(
            serde_json::from_slice::<Value>(&body).unwrap()["asset"],
            PAGE
        );
        assert_eq!(request(br#"{"operation":"write"}"#).0, 400);
        assert_eq!(request(&[0; LIMIT + 1]).0, 400);
    }
}
