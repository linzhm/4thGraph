#[path = "support/loopback.rs"]
mod loopback;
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
    let (archive, view) = fixture();
    let dir = std::env::temp_dir().join(format!(
        "confirmed-{}-{}",
        std::process::id(),
        SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));

    let open_host = |v, dir: &std::path::PathBuf| install(v, dir, 106);
    if let Ok(addr) = std::env::var("OVERLAY_TEST_A") {
        let start = std::env::var("OVERLAY_TEST_START")
            .unwrap()
            .parse()
            .unwrap();
        let b = install(
            view.clone(),
            &std::env::var_os("OVERLAY_TEST_DIR").unwrap().into(),
            start,
        );
        return loopback::receive(
            &b,
            addr.parse().unwrap(),
            std::env::var("OVERLAY_TEST_PHASE").unwrap() == "restart",
            TX,
            view,
            start,
        );
    }
    let beef = hex::decode(archive["beef_hex"].as_str().unwrap()).unwrap();
    assert_eq!(beef.len(), 25241);
    fs::create_dir(&dir).unwrap();
    let mount = |v| open_host(v, &dir);
    let lookup = |s: &LocalServer, service: &str, index: u32, status| {
        http(
            s,
            "/lookup",
            "Content-Type: application/json\r\n",
            json!({"service":service,"query":{"txid":TX,"outputIndex":index}})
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
    let headers =
        |topics: &str| format!("Content-Type: application/octet-stream\r\nX-Topics: {topics}\r\n");
    let empty = json!({"type":"output-list","outputs":[]});
    for (topics, status) in [
        ("tm_large,tm_large", 400),
        ("tm_large,", 400),
        ("tm_large,tm_invalid", 422),
        ("tm_large,tm_duplicate", 422),
    ] {
        http(&s, "/submit", &headers(topics), &beef, status);
    }
    assert_eq!(lookup(&s, "ls_large", 1, 200), empty);
    assert_eq!(fs::read_dir(&dir).unwrap().count(), 0);
    assert_eq!(
        http(
            &s,
            "/requestTopicAnchorTip",
            "Content-Type: application/json\r\nX-BSV-Topic: tm_large",
            b"{}",
            200
        ),
        json!({"topic":"tm_large","blockHeight":-1,"tac":"00".repeat(32)})
    );
    let admitted = |i: u32| json!({"outputsToAdmit":[i],"coinsToRetain":[],"coinsRemoved":[]});
    let packet = |i: u32| json!({"type":"output-list","outputs":[{"beef":beef,"outputIndex":i}]});
    assert_eq!(
        http(&s, "/submit", &headers("tm_large"), &beef, 200),
        json!({"tm_large":admitted(1)})
    );
    assert_eq!(lookup(&s, "ls_confirmed_archive", 0, 200), empty);
    assert_eq!(lookup(&s, "ls_large", 1, 200), packet(1));
    // One-block test topic from H106. An earlier genesis leaves a real gap.
    let initial = s.topic_blocks("tm_large", 106).unwrap();
    assert_eq!(initial.len(), 1);
    let block = &initial[&106];
    assert_eq!(block.admitted.len(), 1);
    assert_eq!(hex::encode(block.admitted[&1]), TX);
    assert_eq!(hex::encode(block.basm_root), TX);
    assert_eq!(hex::encode(block.block_hash), archive["target"]);
    assert_eq!(
        hex::encode(block.tac.unwrap()),
        "fc4f507bd358bba4615ed68d680cee88fc94d67f22fdee3406a7efc58e121707"
    );
    let sparse = s.topic_blocks("tm_large", 102).unwrap();
    assert_eq!(sparse.len(), 1);
    assert_eq!(sparse[&106].tac, None);
    assert!(s
        .topic_blocks("tm_confirmed_archive", 106)
        .unwrap()
        .is_empty());
    for topics in [
        "tm_confirmed_archive, tm_large",
        "tm_large,tm_confirmed_archive",
    ] {
        assert_eq!(
            http(&s, "/submit", &headers(topics), &beef, 200),
            json!({"tm_confirmed_archive":admitted(0),"tm_large":admitted(1)})
        );
    }
    assert_eq!(fs::read_dir(&dir).unwrap().count(), 1);
    assert_eq!(initial, s.topic_blocks("tm_large", 106).unwrap());
    let other = s.topic_blocks("tm_confirmed_archive", 106).unwrap();
    assert_eq!(other[&106].tac, block.tac);
    assert_ne!(other[&106].topic, block.topic);
    drop(s);
    let s = mount(view.clone());
    assert_eq!(initial, s.topic_blocks("tm_large", 106).unwrap());
    assert_eq!(other, s.topic_blocks("tm_confirmed_archive", 106).unwrap());
    assert_eq!(lookup(&s, "ls_confirmed_archive", 0, 200), packet(0));
    assert_eq!(lookup(&s, "ls_large", 1, 200), packet(1));
    for (service, index) in [
        ("ls_large", 0),
        ("ls_confirmed_archive", 1),
        ("ls_unselected", 0),
        ("ls_unselected", 1),
        ("ls_large", 2),
    ] {
        assert_eq!(lookup(&s, service, index, 200), empty);
    }
    assert!(s.topic_blocks("tm_unselected", 106).unwrap().is_empty());
    // B missed the publisher submission. Only A has the BEEF.
    let topic_header = "Content-Type: application/json\r\nX-BSV-Topic: tm_large";
    for (path, body, status) in [
        (
            "/requestTopicAnchorRange",
            json!({"fromHeight":105,"toHeight":106}),
            503,
        ),
        (
            "/requestTopicAnchorRange",
            json!({"fromHeight":106,"toHeight":105}),
            400,
        ),
        (
            "/requestTopicAnchorRange",
            json!({"fromHeight":0,"toHeight":1024}),
            400,
        ),
        (
            "/requestAdmittedList",
            json!({"blockHeight":106,"blockHash":"00".repeat(32)}),
            409,
        ),
    ] {
        http(&s, path, topic_header, body.to_string().as_bytes(), status);
    }
    http(
        &s,
        "/requestTopicAnchorTip",
        "Content-Type: application/json\r\nX-BSV-Topic: tm_confirmed_archive",
        b"{}",
        404,
    );
    http(
        &s,
        "/requestTopicAnchorTip",
        "Content-Type: application/json",
        b"{}",
        400,
    );
    for (path, body, status) in [
        (
            "/requestCompoundMerklePath",
            json!({"blockHeight":105,"txids":[TX]}),
            404,
        ),
        (
            "/requestCompoundMerklePath",
            json!({"blockHeight":106,"txids":[TX,TX]}),
            400,
        ),
        ("/requestRawTransactions", json!({"txids":[]}), 400),
        ("/requestRawTransactions", json!({"txids":["bad"]}), 400),
    ] {
        http(&s, path, topic_header, body.to_string().as_bytes(), status);
    }
    let ancestor = &archive["transactions"]["open"];
    assert_eq!(
        http(
            &s,
            "/requestRawTransactions",
            topic_header,
            json!({"txids":[ancestor]}).to_string().as_bytes(),
            200
        ),
        json!({"transactions":[],"missing":[ancestor]})
    );
    if let Some(root) = std::env::var_os("BASM_TEST_MODULES") {
        let mut child = Command::new("node")
            .arg("tests/support/official.mjs")
            .arg(root)
            .arg(s.address().port().to_string())
            .arg(archive["headers"][4].as_str().unwrap())
            .spawn()
            .unwrap();
        for _ in 0..5 {
            assert!(s.serve_one(Duration::from_secs(6)).unwrap());
        }
        assert!(child.wait().unwrap().success());
    }
    loopback::run(&s, &dir.with_extension("process"), TX);
    let bdir = dir.with_extension("receiver");
    fs::create_dir(&bdir).unwrap();
    let peer = bsv_overlay_host::archive::LocalPeer {
        server: &s,
        genesis: 106,
    };
    let topic = "tm_large";
    let fetch = |id: [u8; 32]| {
        let key = hex::encode(id);
        let answer = http(
            &s,
            "/lookup",
            "Content-Type: application/json\r\n",
            json!({"service":"ls_large","query":{"txid":key,"outputIndex":1}})
                .to_string()
                .as_bytes(),
            200,
        );
        let outputs = answer["outputs"].as_array().unwrap();
        assert_eq!(outputs.len(), 1);
        assert_eq!(outputs[0]["outputIndex"], 1);
        Ok(serde_json::from_value::<Vec<u8>>(outputs[0]["beef"].clone()).unwrap())
    };
    let mut stale = view.clone();
    stale.target = "00".repeat(32);
    let untrusted = open_host(stale, &bdir);
    let mut fetched = false;
    assert!(untrusted
        .reconcile_one(topic, 106, &peer, |id| {
            fetched = true;
            fetch(id)
        })
        .is_err());
    assert!(fetched);
    drop(untrusted);
    let b = open_host(view.clone(), &bdir);
    assert_ne!(b.address(), s.address());
    assert_eq!(lookup(&b, "ls_large", 1, 200), empty);
    assert!(b
        .reconcile_one(topic, 102, &peer, |_| panic!("gap"))
        .is_err());
    assert!(b
        .reconcile_one(topic, 106, &peer, |id| {
            let mut bytes = fetch(id)?;
            bytes.pop();
            Ok(bytes)
        })
        .is_err());
    assert_eq!(fs::read_dir(&bdir).unwrap().count(), 0);
    let got = b.reconcile_one(topic, 106, &peer, fetch).unwrap().unwrap();
    assert_eq!(hex::encode(got), TX);
    assert_eq!(b.topic_blocks(topic, 106).unwrap(), initial);
    assert_eq!(lookup(&b, "ls_confirmed_archive", 0, 200), empty);
    drop(b);
    let b = open_host(view.clone(), &bdir);
    assert_eq!(b.topic_blocks(topic, 106).unwrap(), initial);
    assert_eq!(
        b.reconcile_one(topic, 106, &peer, |_| panic!("unnecessary fetch"))
            .unwrap(),
        None
    );
    assert_eq!(lookup(&b, "ls_large", 1, 200), packet(1));
    println!(
        "BRC136 A={} B(reopened)={} missed=1 recovered=1 refetch=0 wrong-view/truncated refused",
        s.address(),
        b.address()
    );
    drop(b);
    fs::remove_file(bdir.join(TX)).unwrap();
    fs::remove_dir(bdir).unwrap();
    http(&s, "/submit", &headers("tm_unselected"), &beef, 200);
    assert_eq!(
        s.topic_blocks("tm_unselected", 106).unwrap()[&106].admitted,
        block.admitted
    );
    println!(
        "BRC136 H106 position 1 TAC {} sparse H102..106 unknown",
        hex::encode(block.tac.unwrap())
    );
    fs::write(dir.join(TX), bad).unwrap();
    assert!(s.topic_blocks("tm_large", 106).is_err());
    lookup(&s, "ls_large", 1, 503);
    fs::remove_file(dir.join(TX)).unwrap();
    fs::remove_dir(dir).unwrap();
    println!("5 inclusions, 25241 B unchanged, tm_confirmed_archive:0 tm_large:1, atomic refusal, restart and isolation verified");
}

fn fixture() -> (Value, AcceptedView) {
    let archive: Value = serde_json::from_str(include_str!(
        "../../../tests/fixtures/confirmed-path-open.json"
    ))
    .unwrap();
    let view:AcceptedView=serde_json::from_value(json!({"schema":"yns.lease-selected-view/1",
 "checkpoint":archive["checkpoint"],"headers":archive["headers"],"transaction_counts":archive["transaction_counts"],
 "target":"302e463c293312939cc839de47f87f9fec8db8a2a6a846b9cfd5315a6fe7e20f"})).unwrap();
    (archive, view)
}
fn install(v: AcceptedView, dir: &std::path::PathBuf, genesis: u32) -> LocalServer {
    let verifier = Arc::new(PinnedBeef(v));
    let mut host = Host::confirmed_only(verifier, dir.clone());
    for policy in [
        Archive {
            topic: "tm_confirmed_archive",
            service: "ls_confirmed_archive",
            select_outputs: |t| {
                t.amounts
                    .iter()
                    .enumerate()
                    .filter_map(|(i, &v)| (v == 22000).then_some(i as u32))
                    .collect()
            },
        },
        Archive {
            topic: "tm_large",
            service: "ls_large",
            select_outputs: |t| {
                t.amounts
                    .iter()
                    .enumerate()
                    .filter_map(|(i, &v)| (v >= 100000).then_some(i as u32))
                    .collect()
            },
        },
        Archive {
            topic: "tm_unselected",
            service: "ls_unselected",
            select_outputs: |_| vec![0, 1],
        },
        Archive {
            topic: "tm_invalid",
            service: "ls_invalid",
            select_outputs: |t| vec![t.amounts.len() as u32],
        },
        Archive {
            topic: "tm_duplicate",
            service: "ls_duplicate",
            select_outputs: |_| vec![1, 1],
        },
    ] {
        host.register(Arc::new(policy)).unwrap();
    }
    host.enable_basm("tm_large", genesis).unwrap();
    host.enable_basm_evidence("tm_large").unwrap();
    host.bind().unwrap()
}
#[test]
#[ignore = "requires offline BASM_TEST_MODULES for independent SDK verification"]
fn confirmed_two_heights() {
    use bsv_overlay_host::ConfirmationVerifier;
    use namespace_reference::beef;
    let (archive, view) = fixture();
    let original = hex::decode(archive["beef_hex"].as_str().unwrap()).unwrap();
    let events = beef::verify(view.clone(), &original, None).unwrap();
    assert_eq!(events.len(), 5);
    let prefix = beef::export(view.clone(), events[..4].to_vec(), None).unwrap();
    let (again, h, path) = beef::verify_with_path(view.clone(), &prefix, None).unwrap();
    assert_eq!(again, events[..4]);
    assert_eq!((h, path.len()), (105, 71));
    // V1 fixture: marker, count, 5 fixed-length BUMPs, count, tx entries.
    assert_eq!(&prefix[5..5 + 4 * 71], &original[5..5 + 4 * 71]);
    assert_eq!(
        &prefix[6 + 4 * 71..],
        &original[6 + 5 * 71..original.len() - 5280]
    );
    let verifier = PinnedBeef(view.clone());
    for (b, key) in [(&prefix, "open"), (&original, "fake_open")] {
        let t = verifier.verify(b).unwrap();
        assert_eq!(hex::encode(t.txid), archive["transactions"][key]);
        assert_eq!(t.amounts[1], 100000);
    }
    let mut sdk = Command::new("node")
        .arg("tests/support/prefix.mjs")
        .stdin(Stdio::piped())
        .spawn()
        .unwrap();
    sdk.stdin.take().unwrap().write_all(&prefix).unwrap();
    assert!(sdk.wait().unwrap().success());

    let mount = |d| install(view.clone(), d, 105);
    let base = std::env::temp_dir().join(format!(
        "two-heights-{}-{}",
        std::process::id(),
        SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    let (ad, bd) = (base.join("a"), base.join("b"));
    for d in [&base, &ad, &bd] {
        fs::create_dir(d).unwrap();
    }
    let (a, b) = (mount(&ad), mount(&bd));
    let topic = "tm_large";
    let submit = |s: &LocalServer, bytes: &[u8]| {
        assert_eq!(
            http(
                s,
                "/submit",
                "Content-Type: application/octet-stream\r\nX-Topics: tm_large",
                bytes,
                200
            ),
            json!({"tm_large":{"outputsToAdmit":[1],"coinsToRetain":[],"coinsRemoved":[]}})
        )
    };
    submit(&a, &prefix);
    submit(&a, &original);
    let peer = bsv_overlay_host::archive::LocalPeer {
        server: &a,
        genesis: 105,
    };
    assert!(b
        .reconcile_one(topic, 105, &peer, |_| panic!(
            "missing prefix must stop before fetch"
        ))
        .is_err());
    assert!(b.topic_blocks(topic, 105).unwrap().is_empty());
    submit(&b, &prefix);
    let before = b.topic_blocks(topic, 105).unwrap();
    assert_eq!(before.len(), 1);
    assert_eq!(
        hex::encode(before[&105].tac.unwrap()),
        "68bbfc406baf9c9a7653c8facb3223fbbfdc06099072204875fe9e7edb365c4e"
    );
    let expected = a.topic_blocks(topic, 105).unwrap();
    assert_eq!(expected.len(), 2);
    assert_eq!(expected[&105], before[&105]);
    drop(b);
    loopback::phases(&a, &bd, 105);
    let b = mount(&bd);
    assert_eq!(expected, b.topic_blocks(topic, 105).unwrap());
    submit(&b, &original);
    assert_eq!(expected, b.topic_blocks(topic, 105).unwrap());
    drop((a, b));
    for d in [ad, bd] {
        for k in ["open", "fake_open"] {
            fs::remove_file(d.join(archive["transactions"][k].as_str().unwrap())).unwrap();
        }
        fs::remove_dir(d).unwrap();
    }
    fs::remove_dir(base).unwrap();
}

#[test]
#[ignore = "requires offline BASM_TEST_MODULES for independent SDK verification"]
fn confirmed_three_heights_resume() {
    use bsv_overlay_host::{
        archive::{AnchorPeer, LocalPeer},
        ConfirmationVerifier,
    };
    use namespace_reference::beef;
    let (archive, view) = fixture();
    let full = hex::decode(archive["beef_hex"].as_str().unwrap()).unwrap();
    let events = beef::verify(view.clone(), &full, None).unwrap();
    let prefix = |n: usize| {
        let bytes = beef::export(view.clone(), events[..n].to_vec(), None).unwrap();
        let (again, h, path) = beef::verify_with_path(view.clone(), &bytes, None).unwrap();
        assert_eq!(again, events[..n]);
        assert_eq!((h, path.len()), (101 + n as u32, 71));
        assert_eq!(&bytes[5..5 + n * 71], &full[5..5 + n * 71]);
        assert_eq!(
            &bytes[6 + n * 71..],
            &full[361..361 + bytes.len() - 6 - n * 71]
        );
        let mut sdk = Command::new("node")
            .arg("tests/support/prefix.mjs")
            .arg(n.to_string())
            .stdin(Stdio::piped())
            .spawn()
            .unwrap();
        sdk.stdin.take().unwrap().write_all(&bytes).unwrap();
        assert!(sdk.wait().unwrap().success());
        bytes
    };
    let h104 = prefix(3);
    let h105 = prefix(4);
    let verifier = PinnedBeef(view.clone());
    let first = verifier.verify(&h104).unwrap();
    assert_eq!(first.amounts, [22000, 3000, 3000]);
    let base = std::env::temp_dir().join(format!(
        "resume-{}-{}",
        std::process::id(),
        SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    let (ad, bd) = (base.join("a"), base.join("b"));
    for d in [&base, &ad, &bd] {
        fs::create_dir(d).unwrap();
    }
    let mount = |d| install(view.clone(), d, 104);
    let (a, b) = (mount(&ad), mount(&bd));
    const T: &str = "tm_confirmed_archive";
    let submit = |s: &LocalServer, bytes: &[u8], status| {
        let result = http(
            s,
            "/submit",
            "Content-Type: application/octet-stream\r\nX-Topics: tm_confirmed_archive",
            bytes,
            status,
        );
        if status == 200 {
            assert_eq!(result[T]["outputsToAdmit"], json!([0]));
        }
    };
    let declined = http(
        &a,
        "/submit",
        "Content-Type: application/octet-stream\r\nX-Topics: tm_large",
        &h104,
        200,
    );
    assert_eq!(declined["tm_large"]["outputsToAdmit"], json!([]));
    assert!(a.topic_blocks("tm_large", 104).unwrap().is_empty());
    for bytes in [&h104, &h105, &full] {
        submit(&a, bytes, 200);
    }
    submit(&b, &h104, 200);
    let peer = LocalPeer {
        server: &a,
        genesis: 104,
    };
    let (_, end, tac) = peer.tip_anchor_request(T).unwrap();
    assert_eq!(end, 106);
    // The receiver chooses which txids to request. The callback only transports BEEF.
    let fetch = |id: [u8; 32]| {
        let body = json!({"service":"ls_confirmed_archive","query":{"txid":hex::encode(id),"outputIndex":0}});
        let result = http(
            &a,
            "/lookup",
            "Content-Type: application/json",
            &body.to_string().into_bytes(),
            200,
        );
        serde_json::from_value::<Vec<u8>>(result["outputs"][0]["beef"].clone()).unwrap()
    };
    let middle = verifier.verify(&h105).unwrap().txid;
    let last = verifier.verify(&full).unwrap().txid;
    let mut calls = Vec::new();
    assert!(b
        .reconcile_tail(T, 104, &peer, |id| {
            calls.push(id);
            let mut bytes = fetch(id);
            bytes.pop();
            Ok(bytes)
        })
        .is_err());
    assert_eq!(calls, [middle]);
    assert_eq!(b.topic_blocks(T, 104).unwrap().len(), 1);
    calls.clear();
    // Interrupt only when the host has durably admitted the first tail.
    assert!(matches!(
        b.reconcile_tail(T, 104, &peer, |id| {
            calls.push(id);
            if id == last {
                return Err(bsv_overlay_host::AdmissionError::Unavailable);
            }
            Ok(fetch(id))
        }),
        Err(bsv_overlay_host::AdmissionError::Unavailable)
    ));
    assert_eq!(calls, [middle, last]);
    drop(b);
    let b = mount(&bd);
    let progress = b.topic_blocks(T, 104).unwrap();
    assert_eq!(progress.keys().copied().collect::<Vec<_>>(), [104, 105]);
    calls.clear();
    assert!(b
        .reconcile_tail(T, 104, &peer, |id| {
            calls.push(id);
            // A valid BEEF at the wrong height must not advance the cursor.
            Ok(fetch(middle))
        })
        .is_err());
    assert_eq!(calls, [last]);
    assert_eq!(progress, b.topic_blocks(T, 104).unwrap());
    drop(b);
    let b = mount(&bd);
    assert_eq!(
        b.reconcile_tail(T, 104, &peer, |id| Ok(fetch(id))).unwrap(),
        [last]
    );
    assert!(b
        .reconcile_tail(T, 104, &peer, |_| panic!("unexpected refetch"))
        .unwrap()
        .is_empty());
    assert_eq!(
        a.topic_blocks(T, 104).unwrap(),
        b.topic_blocks(T, 104).unwrap()
    );

    // Independent uninterrupted run and a local gap, both through the same entry.
    for gap in [false, true] {
        let d = base.join(if gap { "gap" } else { "continuous" });
        fs::create_dir(&d).unwrap();
        let receiver = install(view.clone(), &d, 104);
        submit(&receiver, &h104, 200);
        if gap {
            submit(&receiver, &full, 200);
            assert!(receiver
                .reconcile_tail(T, 104, &peer, |_| panic!("sparse state"))
                .is_err());
            assert_eq!(receiver.topic_blocks(T, 104).unwrap()[&106].tac, None);
        } else {
            assert_eq!(
                receiver
                    .reconcile_tail(T, 104, &peer, |id| Ok(fetch(id)))
                    .unwrap(),
                [middle, last]
            );
            assert_eq!(
                receiver.topic_blocks(T, 104).unwrap(),
                b.topic_blocks(T, 104).unwrap()
            );
        }
        drop(receiver);
        for entry in fs::read_dir(&d).unwrap() {
            fs::remove_file(entry.unwrap().path()).unwrap();
        }
        fs::remove_dir(d).unwrap();
    }
    println!("host reconcile_tail 104 -> [105,106], interrupted -> resumed [106], hot [], sparse rejected, TAC {}",hex::encode(tac));
    drop((a, b));
    for d in [ad, bd] {
        for k in ["mo", "open", "fake_open"] {
            fs::remove_file(d.join(archive["transactions"][k].as_str().unwrap())).unwrap();
        }
        fs::remove_dir(d).unwrap();
    }
    fs::remove_dir(base).unwrap();
}
