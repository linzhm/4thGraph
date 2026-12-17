//! Static owner data, independent selected heads, only loopback BRC-24 transport.
use super::*;
#[allow(dead_code)]
#[path = "../../../../examples/snapshot/mod.rs"]
mod snapshot;
use namespace_reference::{
    leased_zone::{Cut, Proof, DELEGATION_KIND},
    proof::{zone_root, Record, RecordKey},
    types::Id,
};

fn views() -> [[Head; 2]; 2] {
    let mut v: [[Head; 2]; 2] = [
        include_str!("../../../namespace-app/heads-99.json"),
        include_str!("../../../namespace-app/heads.json"),
    ]
    .map(|s| serde_json::from_str(s).unwrap());
    // Synthetic earlier round. The existing H100 owner packet stays untouched.
    v[0][1].round_id = Id([29; 32]);
    v[0][0].outpoint.txid = Id([53; 32]);
    v[0][0].zone_root = zone_root(&[Record {
        key: RecordKey {
            relative: "pay".into(),
            kind: DELEGATION_KIND.into(),
        },
        value: old_cut(&v[0]),
    }])
    .unwrap();
    assert_ne!(v[0][0].zone_root, v[1][0].zone_root);
    assert_ne!(v[0][1].round_id, v[1][1].round_id);
    v
}
fn old_cut(h: &[Head; 2]) -> String {
    serde_json::to_string(&Cut {
        parent_round_id: h[0].round_id,
        child_root: h[1].root,
        child_round_id: h[1].round_id,
        child_rules: h[1].rules,
    })
    .unwrap()
}
pub(super) fn test_pair() {
    let v = views();
    let mut old: Proof =
        serde_json::from_str(include_str!("../../../namespace-app/proof-99.json")).unwrap();
    old.cut.value = Some(old_cut(&v[0]));
    let a = Arc::new(Namespace::new(v));
    let mut host = Host::default();
    host.register(a.clone()).unwrap();
    let server = host.bind().unwrap();
    assert!(server.address().ip().is_loopback());
    a.select(0, &serde_json::to_vec(&old).unwrap());
    let mut previous = None;
    for restart in [false, true] {
        let child = Command::new(std::env::current_exe().unwrap())
            .args([
                "--delegation-reader",
                &server.address().port().to_string(),
                if restart { "restart" } else { "initial" },
            ])
            .stdout(std::process::Stdio::piped())
            .spawn()
            .unwrap();
        if !restart {
            assert!(server.serve_one(Duration::from_secs(6)).unwrap());
            assert_eq!(a.counts()[0], 1);
            // Current heads arrived before the publisher's H100 packet.
            a.select(1, &[]);
            assert!(server.serve_one(Duration::from_secs(6)).unwrap());
            assert_eq!(a.counts(), [1, 0]);
            a.select(1, include_bytes!("../../../namespace-app/proof.json"));
        }
        assert!(server.serve_one(Duration::from_secs(6)).unwrap());
        let out = child.wait_with_output().unwrap();
        assert!(out.status.success());
        assert_eq!(a.counts()[0], if restart { 2 } else { 1 });
        if let Some(last) = previous {
            assert_eq!(out.stdout, last);
        }
        previous = Some(out.stdout);
    }
    std::io::stdout().write_all(&previous.unwrap()).unwrap();
}
pub(super) fn reader() {
    let port: u16 = std::env::args().nth(2).unwrap().parse().unwrap();
    let peer = std::net::SocketAddr::from(([127, 0, 0, 1], port));
    let v = views();
    use std::sync::atomic::{AtomicUsize, Ordering};
    let calls = Arc::new(AtomicUsize::new(0));
    let count = calls.clone();
    let b = Arc::new(Namespace::new(v.clone()).subscribe(move |heads| {
        count.fetch_add(1, Ordering::SeqCst);
        let (status, bytes) = response(peer, heads)?;
        if status != b"200" {
            return None;
        }
        serde_json::from_slice(&bytes).ok()
    }));
    let mut host = Host::default();
    host.register(b.clone()).unwrap();
    let server = host.bind().unwrap();
    let addr = server.address();
    assert!(addr.ip().is_loopback());
    let initial = std::env::args().nth(3).as_deref() == Some("initial");
    // Synthetic spend coverage, independent of A. Neither creation positions
    // nor lease lineage are supplied by a production chain selector here.
    use namespace_overlay_local::selected::SelectedLeases;
    use namespace_reference::currentness as cs;
    let heads = snapshot::pinned_heads();
    let coverage = cs::Coverage {
        chain: heads[0].chain,
        anchor: Id([7; 32]),
        anchor_height: 90,
        target: heads[0].target,
        target_height: 100,
    };
    let paths = cs::prove(coverage, &[], &heads.each_ref().map(|h| h.outpoint))
        .unwrap()
        .proofs
        .try_into()
        .unwrap();
    let state = SelectedLeases {
        heads,
        created: [cs::Point {
            height: 100,
            transaction_index: 0,
        }; 2],
        checkpoint: cs::Checkpoint {
            coverage,
            root: cs::empty_root(),
        },
    };
    let selected = state.pinned_heads(&paths).unwrap();
    eprintln!("H100 synthetic spend index parent+child unspent chain_verified=false");
    let mut old = None;
    if initial {
        b.ingest_snapshot(&v[0]).unwrap().unwrap().join().unwrap();
        assert_eq!(calls.load(Ordering::SeqCst), 1);
        let answer = read_peer(&server, addr, &v[0]);
        let parsed: serde_json::Value = serde_json::from_slice(&answer).unwrap();
        assert_eq!(parsed["result"]["value"], "192.0.2.10");
        assert!(consume(&v[1], &answer).is_none());
        old = Some(parsed);
        b.ingest_snapshot(selected)
            .unwrap()
            .unwrap()
            .join()
            .unwrap();
        unavailable(&server, &v[1]);
        assert_eq!(calls.load(Ordering::SeqCst), 2);
    }
    // A repeated selection retries after missing evidence, then deduplicates.
    let refresh = b
        .ingest_snapshot(selected)
        .unwrap()
        .expect("prefetch scheduled");
    assert!(b.ingest_snapshot(selected).unwrap().is_none());
    refresh.join().unwrap();
    let expected = if initial { 3 } else { 1 };
    assert_eq!(calls.load(Ordering::SeqCst), expected);
    assert_eq!(b.counts(), [0, 0]);
    assert!(b.ingest_snapshot(selected).unwrap().is_none());
    let cold = read_peer(&server, addr, &v[1]);
    // Independent client comparison after B has fetched the packet.
    let proof = consume(&v[1], &cold).unwrap();
    for bytes in [
        include_bytes!("../../../namespace-app/proof.json").as_slice(),
        proof.as_slice(),
    ] {
        let packet: Proof = serde_json::from_slice(bytes).unwrap();
        assert!(
            matches!(state.read_owner(&paths, "api.pay.mo", "A", &packet).unwrap(),
            namespace_reference::leased_zone::Lookup::Record {authority, value: "192.0.2.56"}
                if authority == &selected[1])
        );
    }
    eprintln!("owner and cached proof independently verified H100 api.pay.mo A 192.0.2.56");
    if let Some(mut prior) = old {
        let current: serde_json::Value = serde_json::from_slice(&cold).unwrap();
        prior["result"]["proof"]["record"] = current["result"]["proof"]["record"].clone();
        assert!(consume(&v[1], &serde_json::to_vec(&prior).unwrap()).is_none());
    }
    assert_eq!(b.counts(), [1, 0]);
    assert_eq!(cold, read_peer(&server, addr, &v[1]));
    assert_eq!(b.counts(), [2, 0]);
    assert_eq!(calls.load(Ordering::SeqCst), expected);
    eprintln!(
        "B pid={} attempts={expected} pinned_heads H100 async_prefetched={}B duplicate=0 first=0 hot=0",
        std::process::id(),
        proof.len()
    );
    std::io::stdout().write_all(&cold).unwrap();
}
