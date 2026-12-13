// Use the synthetic head layout from src/leased_zone.rs and the ordinary
// A record in tests/test_bsv_unified_overlay_regtest.py. No chain or wallet.
use namespace_reference::{
    leased_zone::{Cut, DELEGATION_KIND, Head, prove},
    proof::{Record, RecordKey, zone_root},
    types::{Id, Outpoint},
};
fn id(n: u8) -> Id {
    Id([n; 32])
}
fn point(n: u8) -> Outpoint {
    Outpoint {
        txid: id(n),
        vout: 0,
    }
}
fn head(n: u8, records: &[Record]) -> Head {
    Head {
        chain: id(1),
        target: id(2),
        height: 100,
        root: point(n),
        outpoint: point(n + 1),
        round_id: id(n + 2),
        rules: id(n + 3),
        zone_root: zone_root(records).unwrap(),
        expiry_height: 150,
    }
}
fn main() {
    let records = [Record {
        key: RecordKey {
            relative: "api".into(),
            kind: "A".into(),
        },
        value: "192.0.2.56".into(),
    }];
    let child = head(30, &records);
    let cut = Cut {
        parent_round_id: id(12),
        child_root: child.root,
        child_round_id: child.round_id,
        child_rules: child.rules,
    };
    let parent = [Record {
        key: RecordKey {
            relative: "pay".into(),
            kind: DELEGATION_KIND.into(),
        },
        value: serde_json::to_string(&cut).unwrap(),
    }];
    let proof = prove(&parent, Some(&records), "api.pay.mo", "A").unwrap();
    std::fs::write(
        "heads.json",
        serde_json::to_vec_pretty(&(head(10, &parent), child)).unwrap(),
    )
    .unwrap();
    std::fs::write("proof.json", serde_json::to_vec_pretty(&proof).unwrap()).unwrap();
}
