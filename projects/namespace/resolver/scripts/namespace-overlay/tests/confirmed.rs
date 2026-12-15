use bsv_overlay_host::{archive::Archive, Host, LocalServer};
use namespace_overlay_local::PinnedBeef;
use namespace_reference::beef::AcceptedView;
use serde_json::{json, Value};
use std::{
    fs,
    io::Write,
    process::{Command, Stdio},
    sync::Arc,
    thread,
    time::{Duration, SystemTime},
};

fn http(server: &LocalServer, path: &str, headers: &str, body: &[u8], code: u16) -> Value {
    let url = format!("http://{}{path}", server.address());
    thread::scope(|scope| {
        let client = scope.spawn(move || {
            let mut command = Command::new("curl");
            command.args([
                "-q",
                "--noproxy",
                "*",
                "-sS",
                "--max-time",
                "5",
                "--write-out",
                "\n%{http_code}",
            ]);
            for header in headers.lines() {
                command.args(["-H", header]);
            }
            let mut req = command
                .args(["--data-binary", "@-", &url])
                .stdin(Stdio::piped())
                .stdout(Stdio::piped())
                .spawn()
                .unwrap();
            req.stdin.take().unwrap().write_all(body).unwrap();
            let reply = req.wait_with_output().unwrap();
            assert!(reply.status.success());
            let text = String::from_utf8(reply.stdout).unwrap();
            let (data, status) = text.rsplit_once('\n').unwrap();
            assert_eq!(status, code.to_string());
            serde_json::from_str(data).unwrap()
        });
        assert!(server.serve_one(Duration::from_secs(5)).unwrap());
        client.join().unwrap()
    })
}
#[test]
fn confirmed_history_http() {
    const TX: &str = "89250a27ccef7e9170ce7f848377529aa1bd2ac8ec8a1d7af43a99320d7f5691";
    const HEADERS: &str =
        "Content-Type: application/octet-stream\r\nX-Topics: tm_confirmed_archive\r\n";
    let archive: Value = serde_json::from_str(include_str!(
        "../../../tests/fixtures/confirmed-path-open.json"
    ))
    .unwrap();
    let beef = hex::decode(archive["beef_hex"].as_str().unwrap()).unwrap();
    assert_eq!(beef.len(), 25241);
    let view:AcceptedView=serde_json::from_value(json!({"schema":"yns.lease-selected-view/1",
 "checkpoint":archive["checkpoint"],"headers":archive["headers"],"transaction_counts":archive["transaction_counts"],
 "target":"302e463c293312939cc839de47f87f9fec8db8a2a6a846b9cfd5315a6fe7e20f"})).unwrap();
    let dir = std::env::temp_dir().join(format!(
        "confirmed-{}-{}",
        std::process::id(),
        SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    fs::create_dir(&dir).unwrap();
    let mount = |v| {
        let verifier = Arc::new(PinnedBeef(v));
        let mut host = Host::confirmed_only(verifier.clone());
        host.register(Arc::new(Archive::new(dir.clone(), verifier)))
            .unwrap();
        host.bind().unwrap()
    };
    let lookup = |s: &LocalServer, status| {
        http(
            s,
            "/lookup",
            "Content-Type: application/json\r\n",
            json!({"service":"ls_confirmed_archive","query":{"txid":TX,"outputIndex":0}})
                .to_string()
                .as_bytes(),
            status,
        )
    };
    let mut unknown = view.clone();
    unknown.headers.clear();
    unknown.transaction_counts.clear();
    http(&mount(unknown), "/submit", HEADERS, &beef, 422);
    let mut wrong = view.clone();
    wrong.target = "00".repeat(32);
    http(&mount(wrong), "/submit", HEADERS, &beef, 422);
    let s = mount(view.clone());
    for headers in [
        "Content-Type: application/octet-stream\r\n",
        "Content-Type: application/octet-stream\r\nX-Topics: tm_other\r\n",
        "Content-Type: application/octet-stream\r\nX-Topics: tm_confirmed_archive,tm_other\r\n",
    ] {
        http(&s, "/submit", headers, &beef, 400);
    }
    http(
        &s,
        "/submit",
        "Content-Type: application/json\r\n",
        &beef,
        415,
    );
    http(&s, "/submit", HEADERS, b"", 400);
    http(&s, "/submit", HEADERS, &beef[..beef.len() - 1], 422);
    let mut bad = beef.clone();
    bad[12] ^= 1;
    http(&s, "/submit", HEADERS, &bad, 422);
    assert_eq!(lookup(&s, 200), json!({"type":"output-list","outputs":[]}));
    assert_eq!(fs::read_dir(&dir).unwrap().count(), 0);
    for _ in 0..2 {
        assert_eq!(
            http(&s, "/submit", HEADERS, &beef, 200),
            json!({"tm_confirmed_archive":{"outputsToAdmit":[0],"coinsToRetain":[],"coinsRemoved":[]}})
        );
    }
    assert_eq!(fs::read_dir(&dir).unwrap().count(), 1);
    drop(s);
    let s = mount(view);
    assert_eq!(
        lookup(&s, 200),
        json!({"type":"output-list","outputs":[{"beef":beef,"outputIndex":0}]})
    );
    fs::write(dir.join(TX), bad).unwrap();
    lookup(&s, 503);
    fs::remove_file(dir.join(TX)).unwrap();
    fs::remove_dir(dir).unwrap();
    println!(
        "5 inclusions, 25241 B, duplicate idempotent, restart byte-equal, corrupted index refused"
    );
}
