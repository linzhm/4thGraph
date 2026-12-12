//! Read the two existing local records from room_lobby.py. They describe
//! expectations only. A matching digest cannot authenticate a live peer.
use super::{AppError, has_fields, lower_hex, public_plan};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

fn digest(value: &Value) -> String {
    format!("{:x}", Sha256::digest(serde_json::to_vec(value).unwrap()))
}

pub(super) fn candidate(records: &Value, pin: &str) -> Result<Value, AppError> {
    checked(records, pin).ok_or_else(|| AppError::request("inconsistent local matchmaking records"))
}

fn checked(records: &Value, pin: &str) -> Option<Value> {
    let prepared = &records["prepared"];
    let confirmed = &records["confirmed"];
    let terms = &prepared["terms"];
    let organizer = lower_hex(&prepared["organizer"], 66)?;
    let roster = confirmed["roster"].as_array()?;
    let players = prepared["players"].as_array()?;
    let own = usize::try_from(prepared["seat"].as_u64()?).ok()?;
    if !has_fields(
        prepared,
        &["organizer", "terms", "seat", "players", "peer_reference"],
    ) || !has_fields(
        confirmed,
        &["status", "room_code", "roster", "roster_sha256"],
    ) || !(organizer.starts_with("02") || organizer.starts_with("03"))
        || confirmed["status"] != "match_confirmed"
        || confirmed["room_code"] != terms["room_code"]
        || public_plan(terms)?.seats != 2
        || roster.len() != 2
        || players.len() != 2
        || roster.get(own)?["peer_reference"] != prepared["peer_reference"]
    {
        return None;
    }
    let offer = json!({"kind":"roster","room_code":terms["room_code"],"terms_sha256":digest(terms),"roster":roster});
    if confirmed["roster_sha256"] != digest(&json!({"organizer":organizer,"offer":offer})) {
        return None;
    }
    let mut candidates = vec![];
    for (seat, peer) in roster.iter().enumerate() {
        if !has_fields(peer, &["seat", "mailbox", "peer_reference"])
            || peer["seat"].as_u64() != Some(seat as u64)
            || peer["mailbox"] != players[seat]
        {
            return None;
        }
        candidates.push(
            json!({"seat":seat,"identity_key":lower_hex(&peer["mailbox"],66)?,
            "rendezvous_ref":lower_hex(&peer["peer_reference"],64)?}),
        );
    }
    let source = &digest(&json!([organizer, terms["room_code"]]))[..32];
    Some(
        json!({"source":source,"table":format!("{source}-1"),"self_seat":own,
        "terms":terms,"candidates":candidates,"poker_wasm_sha256":pin}),
    )
}

#[cfg(all(test, feature = "poker"))]
mod tests {
    use super::*;

    #[test]
    fn confirmed_records_are_consistent_and_poker_rechecks_the_delivery() {
        let terms = super::super::tests::plan();
        let players = [
            format!("02{}", "01".repeat(32)),
            format!("03{}", "02".repeat(32)),
        ];
        let organizer = format!("02{}", "03".repeat(32));
        let roster = json!([
            {"seat":0,"mailbox":players[0],"peer_reference":"ab".repeat(32)},
            {"seat":1,"mailbox":players[1],"peer_reference":"cd".repeat(32)}
        ]);
        let reviewed = digest(&json!({"organizer":organizer,"offer":{"kind":"roster",
            "room_code":terms["room_code"],"terms_sha256":digest(&terms),"roster":roster}}));
        let mut records = json!({"prepared":{"organizer":organizer,"seat":0,"players":players,
            "peer_reference":roster[0]["peer_reference"],"terms":terms},
            "confirmed":{"roster":roster,"roster_sha256":reviewed,"room_code":terms["room_code"],"status":"match_confirmed"}});
        let pin = "aa".repeat(32);
        let data = candidate(&records, &pin).unwrap();
        records["confirmed"]["roster"][1]["peer_reference"] = json!("ef".repeat(32));
        assert!(candidate(&records, &pin).is_err());
        let deliver = |candidate: Value| {
            crate::poker::dispatch(
                json!({
                    "operation":"local-entry","loaded_sha256":pin,"candidate":candidate
                }),
                |_| panic!("entry must not use a callback"),
            )
        };
        let receipt = deliver(data.clone()).unwrap();
        assert_eq!(receipt["seated"], false);
        assert!(receipt.get("candidates").is_none());
        for (path, value) in [
            ("/self_seat", json!(2)),
            ("/candidates/0/seat", json!(1)),
            ("/candidates/1/identity_key", json!(players[0])),
            ("/candidates/0/rendezvous_ref", json!("cd".repeat(32))),
            ("/poker_wasm_sha256", json!("cd".repeat(32))),
            ("/terms/seat_order", json!([1, 0])),
            ("/terms/rules/button", json!(2)),
        ] {
            let mut altered = data.clone();
            *altered.pointer_mut(path).unwrap() = value;
            assert!(deliver(altered).is_err(), "{path}");
        }
        let mut extra = data;
        extra["candidates"][1]["certificate_sha256"] = json!("aa".repeat(32));
        assert!(deliver(extra).is_err());
    }
}
