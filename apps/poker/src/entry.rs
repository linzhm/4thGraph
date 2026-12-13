//! Private Plan 9 delivery. A candidate is pending until Node can bind each
//! authenticated identity to its live session and Poker confirms the v1 setup.
use crate::{
    AppError,
    terms::{has_fields, lower_hex, public_plan},
};
use serde_json::{Value, json};
use std::collections::BTreeSet;

pub(super) fn receive(request: &Value) -> Result<Value, AppError> {
    validate(request).ok_or_else(|| AppError::request("invalid Poker candidate handoff"))
}

fn validate(request: &Value) -> Option<Value> {
    let input = &request["candidate"];
    let loaded = lower_hex(&request["loaded_sha256"], 64)?;
    if !has_fields(request, &["operation", "candidate", "loaded_sha256"])
        || !has_fields(
            input,
            &[
                "source",
                "table",
                "terms",
                "self_seat",
                "candidates",
                "poker_wasm_sha256",
            ],
        )
        || input["poker_wasm_sha256"] != loaded
    {
        return None;
    }
    let source = lower_hex(&input["source"], 32)?;
    let table = input["table"].as_str()?;
    let sequence = table.strip_prefix(source)?.strip_prefix('-')?;
    let number = sequence.parse::<u64>().ok()?;
    let terms = &input["terms"];
    let seats = public_plan(terms)?.seats;
    let own = input["self_seat"].as_u64()?;
    let candidates = input["candidates"].as_array()?;
    if number == 0
        || number.to_string() != sequence
        || candidates.len() != seats
        || own >= seats as u64
        || terms["rules"]["button"].as_u64()? >= seats as u64
    {
        return None;
    }
    let mut identities = BTreeSet::new();
    let mut contacts = BTreeSet::new();
    for (index, peer) in candidates.iter().enumerate() {
        let key = lower_hex(&peer["identity_key"], 66)?;
        let contact = peer["rendezvous_ref"].as_str()?;
        if !has_fields(peer, &["seat", "identity_key", "rendezvous_ref"])
            || peer["seat"].as_u64() != Some(index as u64)
            || !(key.starts_with("02") || key.starts_with("03"))
            || !(1..=256).contains(&contact.len())
            || !contact
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b".:_-".contains(&b))
            || !identities.insert(key)
            || !contacts.insert(contact)
        {
            return None;
        }
    }
    Some(
        json!({"status":"awaiting_authenticated_peers","table":table,
                "small_blind":terms["rules"]["small_blind"],"big_blind":terms["rules"]["big_blind"],
                "buy_in_per_seat":terms["rules"]["buy_in_per_seat"],
                "self_seat":own,"seat_count":seats,"seated":false,"funding_authorized":false}),
    )
}
