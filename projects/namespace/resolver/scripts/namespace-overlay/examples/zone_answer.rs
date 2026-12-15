//! One offline fixture query. Output the unmodified BRC-24 response.
use bsv_overlay_host::Host;
use namespace_overlay_local::Namespace;
use namespace_reference::leased_zone::Head;
use std::{io::Write, process::Command, sync::Arc, thread, time::Duration};
fn main() {
    let heads: [Head; 2] =
        serde_json::from_str(include_str!("../../namespace-app/heads.json")).unwrap();
    let question = serde_json::json!({"service":"ls_namespace","query":{"name":"api.pay.mo","operation":"record","kind":"A","height":heads[0].height,"target":heads[0].target}});
    let module = Arc::new(Namespace::new([heads.clone(), heads]));
    let original = include_bytes!("../../namespace-app/proof.json");
    module.select(0, original);
    let mut host = Host::default();
    host.register(module.clone()).unwrap();
    let server = host.bind().unwrap();
    let address = server.address();
    assert!(address.ip().is_loopback());
    let task = thread::spawn(move || server.serve_one(Duration::from_secs(6)).unwrap());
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
    task.join().unwrap();
    assert!(response.status.success());
    assert_eq!(module.counts(), [1, original.len()]);
    std::io::stdout().write_all(&response.stdout).unwrap();
}
