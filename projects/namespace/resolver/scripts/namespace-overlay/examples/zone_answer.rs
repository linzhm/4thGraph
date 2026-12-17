//! One offline fixture query. Output the unmodified BRC-24 response.
use bsv_overlay_host::Host;
use namespace_overlay_local::Namespace;
use namespace_reference::leased_zone::Head;
use std::{io::Write, process::Command, sync::Arc, thread, time::Duration};
fn response(address: std::net::SocketAddr, heads: &[Head; 2]) -> Option<(Vec<u8>, Vec<u8>)> {
    let question = serde_json::json!({"service":"ls_namespace","query":{"name":"api.pay.mo","operation":"record","kind":"A","height":heads[0].height,"target":heads[0].target}});
    let response = Command::new("curl")
        .args([
            "-q",
            "--noproxy",
            "*",
            "--max-time",
            "5",
            "--max-filesize",
            "65536",
            "--write-out",
            "%{http_code}",
            "--silent",
            "--show-error",
            "-H",
            "Content-Type: application/json",
            "--data-binary",
            &question.to_string(),
            &format!("http://{address}/lookup"),
        ])
        .output()
        .ok()?;
    if !response.status.success() {
        return None;
    }
    let mut bytes = response.stdout;
    let status = bytes.split_off(bytes.len().checked_sub(3)?);
    Some((status, bytes))
}
fn request(address: std::net::SocketAddr, heads: &[Head; 2], status: u16) -> Vec<u8> {
    let (code, bytes) = response(address, heads).unwrap();
    assert_eq!(code, status.to_string().as_bytes());
    bytes
}
fn fetch(address: std::net::SocketAddr, heads: &[Head; 2]) -> Vec<u8> {
    request(address, heads, 200)
}
fn unavailable(server: &bsv_overlay_host::LocalServer, heads: &[Head; 2]) {
    thread::scope(|scope| {
        let task = scope.spawn(|| server.serve_one(Duration::from_secs(6)).unwrap());
        let body = request(server.address(), heads, 503);
        assert!(task.join().unwrap());
        assert!(!String::from_utf8_lossy(&body).contains("192.0.2."));
    });
}
fn read_peer(
    server: &bsv_overlay_host::LocalServer,
    address: std::net::SocketAddr,
    heads: &[Head; 2],
) -> Vec<u8> {
    thread::scope(|scope| {
        let task = scope.spawn(|| server.serve_one(Duration::from_secs(6)).unwrap());
        let answer = fetch(address, heads);
        assert!(task.join().unwrap());
        answer
    })
}

// Use B's selected heads. Never import a peer's value hint, height or head.
fn consume(heads: &[Head; 2], bytes: &[u8]) -> Option<Vec<u8>> {
    use namespace_reference::leased_zone::{verify, Lookup, Proof};
    let answer: serde_json::Value = serde_json::from_slice(bytes).ok()?;
    if answer["type"] != "freeform" {
        return None;
    }
    let proof: Proof = serde_json::from_value(answer["result"]["proof"].clone()).ok()?;
    match verify(&heads[0], Some(&heads[1]), "api.pay.mo", "A", &proof).ok()? {
        Lookup::Record { authority, .. } if authority == &heads[1] => {
            serde_json::to_vec(&proof).ok()
        }
        _ => None,
    }
}
#[path = "zone_answer/delegation.rs"]
mod delegation;

fn main() {
    if std::env::args().nth(1).as_deref() == Some("--delegation") {
        return delegation::test_pair();
    }
    if std::env::args().nth(1).as_deref() == Some("--delegation-reader") {
        return delegation::reader();
    }
    let restart = std::env::args().nth(1).as_deref() == Some("--cold");
    let pair = match std::env::args().skip(1).collect::<Vec<_>>().as_slice() {
        [] => false,
        [a] if a == "--pair" || a == "--cold" => true,
        _ => panic!("usage: zone_answer [--pair|--cold]"),
    };
    let views: [[Head; 2]; 2] = [
        include_str!("../../namespace-app/heads-99.json"),
        include_str!("../../namespace-app/heads.json"),
    ]
    .map(|s| serde_json::from_str(s).unwrap());
    let packets: [&[u8]; 2] = [
        include_bytes!("../../namespace-app/proof-99.json"),
        include_bytes!("../../namespace-app/proof.json"),
    ];
    let mut hosts = vec![];
    for _ in 0..if pair { 2 } else { 1 } {
        let module = Arc::new(Namespace::new(views.clone()));
        let mut host = Host::default();
        host.register(module.clone()).unwrap();
        let server = host.bind().unwrap();
        let address = server.address();
        assert!(address.ip().is_loopback());
        hosts.push((module, server, address));
    }
    if restart {
        let (b, server, address) = hosts.pop().unwrap();
        let (a, peer, endpoint) = hosts.pop().unwrap();
        // A is never consulted by these ordinary B requests.
        b.select(1, &[]);
        unavailable(&server, &views[1]);
        assert_eq!(b.counts(), [1, 0]);
        b.select(0, packets[0]);
        let old = read_peer(&server, address, &views[0]);
        assert!(consume(&views[0], &old).is_some());
        b.select(1, &[]);
        unavailable(&server, &views[1]);
        assert_eq!(b.counts(), [1, 0]);
        a.select(1, packets[1]);
        let answer = read_peer(&peer, endpoint, &views[1]);
        assert_eq!(a.counts(), [1, packets[1].len()]);
        let proof = consume(&views[1], &answer).unwrap();
        b.select(1, &proof);
        let cold = read_peer(&server, address, &views[1]);
        assert_eq!(cold, answer);
        drop(peer);
        drop(a);
        // Discard B's source bytes too. Same-view cache must stand on its own.
        b.select(1, &[]);
        let hot = read_peer(&server, address, &views[1]);
        assert_eq!(hot, cold);
        assert_eq!(b.counts(), [1, 0]);
        eprintln!(
            "pid={} missing=503 pulls=1 hot_source=0",
            std::process::id()
        );
        std::io::stdout().write_all(&hot).unwrap();
        return;
    }
    let mut prior: Option<Vec<u8>> = None;
    for view in if pair { 0..2 } else { 1..2 } {
        for (i, (module, server, address)) in hosts.iter().enumerate() {
            let pulled;
            let packet = if i == 1 && view == 1 {
                let (a, peer, endpoint) = &hosts[0];
                assert!(consume(&views[view], prior.as_deref().unwrap()).is_none());
                let before = a.counts();
                let answer = read_peer(peer, *endpoint, &views[view]);
                pulled = consume(&views[view], &answer).expect("B rejected peer proof");
                assert_eq!(a.counts(), [before[0] + 1, before[1]]);
                eprintln!(
                    "B pulled {} B once via A /lookup; stale evidence rejected",
                    answer.len()
                );
                pulled.as_slice()
            } else {
                packets[view]
            };
            module.select(view, packet);
            let mut first = None;
            for attempt in 1..=if pair { 2 } else { 1 } {
                let bytes = read_peer(server, *address, &views[view]);
                if i == 1 && view == 0 {
                    prior = Some(bytes.clone());
                }
                if i == 1 && view == 1 {
                    assert_eq!(hosts[0].0.counts()[0], 3);
                }
                assert_eq!(module.counts(), [attempt, packet.len()]);
                if let Some(ref prior) = first {
                    assert_eq!(prior, &bytes);
                } else {
                    std::io::stdout().write_all(&bytes).unwrap();
                    if pair {
                        println!();
                    }
                    first = Some(bytes);
                }
            }
            if pair {
                eprintln!(
                    "host {i} height {} cold {} B hot 0 B",
                    views[view][0].height,
                    packet.len()
                );
            }
        }
    }
}
