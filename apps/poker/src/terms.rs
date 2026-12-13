//! Canonical v1 plan validation shared by the Room and Poker guests.
use serde_json::Value;

pub(crate) const ROOM_SCHEMA: &str = "4thgraph.poker-room/1";
pub(crate) const ROOM_PROFILE: &str = "poker-406-table-v1-paired-windows";
pub(crate) const TESTNET_GENESIS: &str =
    "000000000933ea01ad0ee984209779baaec3ced90fa3f408719526f8d77f4943";
const TESTNET_GENESIS_ACTIVATION: u32 = 1_344_302;

pub(crate) fn has_fields(value: &Value, fields: &[&str]) -> bool {
    value.as_object().is_some_and(|object| {
        object.len() == fields.len() && fields.iter().all(|field| object.contains_key(*field))
    })
}

pub(crate) fn has_room_fields(value: &Value, fields: &[&str]) -> bool {
    value.as_object().is_some_and(|object| {
        object.len() == fields.len() + usize::from(object.contains_key("allow_viewers"))
            && fields.iter().all(|field| object.contains_key(*field))
    })
}

pub(crate) fn lower_hex(value: &Value, length: usize) -> Option<&str> {
    let encoded = value.as_str()?;
    (encoded.len() == length
        && encoded
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)))
    .then_some(encoded)
}

#[cfg(feature = "lobby")]
pub(crate) fn seat_count(value: &Value) -> Option<usize> {
    let seats = usize::try_from(value.as_u64()?).ok()?;
    (2..=6).contains(&seats).then_some(seats)
}

#[derive(PartialEq, Eq)]
pub(crate) struct PlanPin<'a> {
    pub(crate) seats: usize,
    pub(crate) allow_viewers: bool,
    checkpoint_height: u32,
    checkpoint_hash: &'a str,
    manifest_sha256: &'a str,
}

pub(crate) fn plan_pin<'a>(
    seats: usize,
    allow_viewers: bool,
    height: &Value,
    hash: &'a Value,
    manifest: &'a Value,
) -> Option<PlanPin<'a>> {
    let checkpoint_height = u32::try_from(height.as_u64()?).ok()?;
    let checkpoint_hash = lower_hex(hash, 64)?;
    let manifest_sha256 = lower_hex(manifest, 64)?;
    (checkpoint_height >= TESTNET_GENESIS_ACTIVATION
        && checkpoint_hash != TESTNET_GENESIS
        && checkpoint_hash.as_bytes().iter().any(|byte| *byte != b'0'))
    .then_some(PlanPin {
        seats,
        allow_viewers,
        checkpoint_height,
        checkpoint_hash,
        manifest_sha256,
    })
}

fn public_rules(rules: &Value) -> bool {
    // Validate the public v1 fields without selecting wagers, fees or other game rules.
    has_fields(
        rules,
        &[
            "game",
            "path",
            "profile",
            "button",
            "small_blind",
            "big_blind",
            "buy_in_per_seat",
            "bond_per_seat",
            "fee_reserve_per_seat",
        ],
    ) && rules["game"] == "holdem"
        && rules["path"] == "ordinary-funded-showdown-v1"
        && rules["profile"] == "signed-rules-v1"
        && [
            "button",
            "small_blind",
            "big_blind",
            "buy_in_per_seat",
            "bond_per_seat",
            "fee_reserve_per_seat",
        ]
        .iter()
        .all(|field| rules[*field].as_u64().is_some())
}

pub(crate) fn public_plan(terms: &Value) -> Option<PlanPin<'_>> {
    if !has_room_fields(
        terms,
        &[
            "schema",
            "room_code",
            "seat_order",
            "rules",
            "network",
            "profile",
            "poker_contract",
        ],
    ) || terms["schema"] != ROOM_SCHEMA
        || terms["profile"] != ROOM_PROFILE
        || !public_rules(&terms["rules"])
    {
        return None;
    }
    let allow_viewers = match terms.get("allow_viewers") {
        None => false,
        Some(Value::Bool(true)) => true,
        _ => return None,
    };
    lower_hex(&terms["room_code"], 32)?;
    let order = terms["seat_order"].as_array()?;
    if !(2..=6).contains(&order.len())
        || order
            .iter()
            .enumerate()
            .any(|(seat, entry)| entry.as_u64() != Some(seat as u64))
    {
        return None;
    }
    let network = &terms["network"];
    let checkpoint = &network["checkpoint"];
    let contract = &terms["poker_contract"];
    if !has_fields(network, &["name", "genesis", "checkpoint"])
        || network["name"] != "bsv-testnet"
        || network["genesis"] != TESTNET_GENESIS
        || !has_fields(checkpoint, &["height", "hash"])
        || !has_fields(contract, &["contract", "version", "manifest_sha256"])
        || contract["contract"] != "4thgraph.poker"
        || contract["version"].as_u64() != Some(1)
    {
        return None;
    }
    plan_pin(
        order.len(),
        allow_viewers,
        &checkpoint["height"],
        &checkpoint["hash"],
        &contract["manifest_sha256"],
    )
}
