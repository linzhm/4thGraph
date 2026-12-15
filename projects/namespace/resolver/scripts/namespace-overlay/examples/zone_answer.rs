//! One offline fixture query. Output the unmodified BRC-24 response.
use bsv_overlay_host::Host;
use namespace_overlay_local::Namespace;
use namespace_reference::leased_zone::Head;
use std::{io::Write, process::Command, sync::Arc, thread, time::Duration};
fn fetch(address: std::net::SocketAddr, heads: &[Head; 2]) -> Vec<u8> {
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
            "--fail",
            "--silent",
            "--show-error",
            "-H",
            "Content-Type: application/json",
            "--data-binary",
            &question.to_string(),
            &format!("http://{address}/lookup"),
        ])
        .output()
        .unwrap();
    assert!(response.status.success());
    response.stdout
}
fn main() {
    let pair = match std::env::args().skip(1).collect::<Vec<_>>().as_slice() {
        [] => false,
        [a] if a == "--pair" => true,
        _ => panic!("usage: zone_answer [--pair]"),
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
    for view in if pair { 0..2 } else { 1..2 } {
        for (i, (module, server, address)) in hosts.iter().enumerate() {
            module.select(view, packets[view]);
            let mut first = None;
            for attempt in 1..=if pair { 2 } else { 1 } {
                let bytes = thread::scope(|scope| {
                    let task = scope.spawn(|| server.serve_one(Duration::from_secs(6)).unwrap());
                    let answer = fetch(*address, &views[view]);
                    assert!(task.join().unwrap());
                    answer
                });
                assert_eq!(module.counts(), [attempt, packets[view].len()]);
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
                    packets[view].len()
                );
            }
        }
    }
}
