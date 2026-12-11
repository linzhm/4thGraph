use std::{collections::BTreeSet, net::Ipv4Addr};

use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use crate::AppError;

const ROOM_SCHEMA: &str = "4thgraph.poker-room/1";
const ROOM_PROFILE: &str = "poker-406-table-v1-paired-windows";
const TESTNET_GENESIS: &str = "000000000933ea01ad0ee984209779baaec3ced90fa3f408719526f8d77f4943";
const TESTNET_GENESIS_ACTIVATION: u32 = 1_344_302;

fn has_fields(value: &Value, fields: &[&str]) -> bool {
    value.as_object().is_some_and(|object| {
        object.len() == fields.len() && fields.iter().all(|field| object.contains_key(*field))
    })
}

fn has_room_fields(value: &Value, fields: &[&str]) -> bool {
    value.as_object().is_some_and(|object| {
        object.len() == fields.len() + usize::from(object.contains_key("allow_viewers"))
            && fields.iter().all(|field| object.contains_key(*field))
    })
}

fn lower_hex(value: &Value, length: usize) -> Option<&str> {
    let encoded = value.as_str()?;
    (encoded.len() == length
        && encoded
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)))
    .then_some(encoded)
}

fn seat_count(value: &Value) -> Option<usize> {
    let seats = usize::try_from(value.as_u64()?).ok()?;
    (2..=6).contains(&seats).then_some(seats)
}

#[derive(PartialEq, Eq)]
struct PlanPin<'a> {
    seats: usize,
    allow_viewers: bool,
    checkpoint_height: u32,
    checkpoint_hash: &'a str,
    manifest_sha256: &'a str,
}

fn plan_pin<'a>(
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

fn public_plan(terms: &Value) -> Option<PlanPin<'_>> {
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

fn private_endpoint(endpoint: &Value) -> Option<&str> {
    let text = endpoint.as_str()?;
    let (host, port) = text.split_once(':')?;
    let ip: Ipv4Addr = host.parse().ok()?;
    let port_number: u16 = port.parse().ok()?;
    let [first, second, ..] = ip.octets();
    let tailnet = first == 100 && (64..128).contains(&second);
    (port_number != 0
        && port == port_number.to_string()
        && host == ip.to_string()
        && (ip.is_loopback() || ip.is_private() || tailnet))
        .then_some(text)
}

fn valid_roster(value: &Value, seats: usize) -> Option<()> {
    let roster = value.as_array()?;
    if roster.len() != seats {
        return None;
    }
    let mut endpoints = BTreeSet::new();
    let mut identities = BTreeSet::new();
    let mut fingerprints = BTreeSet::new();
    for (seat, entry) in roster.iter().enumerate() {
        if !has_fields(
            entry,
            &["seat", "endpoint", "identity_key", "certificate_sha256"],
        ) || entry["seat"].as_u64() != Some(seat as u64)
        {
            return None;
        }
        let identity = lower_hex(&entry["identity_key"], 66)?;
        if !(identity.starts_with("02") || identity.starts_with("03"))
            || !endpoints.insert(private_endpoint(&entry["endpoint"])?)
            || !identities.insert(identity)
            || !fingerprints.insert(lower_hex(&entry["certificate_sha256"], 64)?)
        {
            return None;
        }
    }
    Some(())
}

fn create_invite(
    request: &Value,
    host: impl FnOnce(&Value) -> Result<Value, AppError>,
) -> Result<Value, AppError> {
    if !has_room_fields(
        request,
        &[
            "operation",
            "seats",
            "checkpoint_height",
            "checkpoint_hash",
            "manifest_sha256",
        ],
    ) {
        return Err(AppError::request(
            "create-invite requires the public room pins and seat count with optional allow_viewers",
        ));
    }
    let allow_viewers = match request.get("allow_viewers") {
        None => false,
        Some(Value::Bool(allowed)) => *allowed,
        _ => return Err(AppError::request("allow_viewers must be a boolean")),
    };
    let seats = seat_count(&request["seats"])
        .ok_or_else(|| AppError::request("room requires two to six seats"))?;
    let expected = plan_pin(
        seats,
        allow_viewers,
        &request["checkpoint_height"],
        &request["checkpoint_hash"],
        &request["manifest_sha256"],
    )
    .ok_or_else(|| AppError::request("invalid room checkpoint or Poker package pin"))?;
    let response = host(request)?;
    if !has_fields(&response, &["status", "terms"])
        || response["status"] != "invitation_created"
        || public_plan(&response["terms"]).as_ref() != Some(&expected)
    {
        return Err(AppError::host(
            "created invitation differs from the requested public plan",
        ));
    }
    Ok(response)
}

fn room_status(
    request: &Value,
    host: impl FnOnce(&Value) -> Result<Value, AppError>,
) -> Result<Value, AppError> {
    if !has_fields(request, &["operation", "room_commitment"]) {
        return Err(AppError::request(
            "room-status requires only the public room commitment",
        ));
    }
    let commitment = lower_hex(&request["room_commitment"], 64)
        .ok_or_else(|| AppError::request("invalid room commitment"))?;
    let response = host(request)?;
    if !has_fields(&response, &["status", "commitment", "terms", "roster"])
        || response["status"] != "room_confirmed"
        || response["commitment"].as_str() != Some(commitment)
    {
        return Err(AppError::host(
            "host did not return the matching confirmed room receipt",
        ));
    }
    let plan = public_plan(&response["terms"])
        .ok_or_else(|| AppError::host("invalid confirmed room terms"))?;
    valid_roster(&response["roster"], plan.seats)
        .ok_or_else(|| AppError::host("invalid confirmed room roster"))?;
    let mut setup = json!({"terms": response["terms"], "roster": response["roster"]});
    // The validated schema uses ASCII text and integers so Python's room encoder emits the same bytes.
    setup.sort_all_objects();
    let canonical = serde_json::to_vec(&setup)
        .map_err(|_| AppError::host("cannot encode confirmed room evidence"))?;
    if format!("{:x}", Sha256::digest(canonical)) != commitment {
        return Err(AppError::host(
            "confirmed room evidence differs from its commitment",
        ));
    }
    let mut status = json!({"status": "room_confirmed", "commitment": commitment,
                            "seat_count": plan.seats, "funding_authorized": false});
    if plan.allow_viewers {
        status["allow_viewers"] = Value::Bool(true);
    }
    Ok(status)
}

pub fn dispatch(
    request: Value,
    host: impl FnOnce(&Value) -> Result<Value, AppError>,
) -> Result<Value, AppError> {
    match request["operation"].as_str() {
        Some("create-invite") => create_invite(&request, host),
        Some("room-status") => room_status(&request, host),
        _ => Err(AppError::request("unsupported Poker Room operation")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn plan() -> Value {
        json!({
            "schema": ROOM_SCHEMA, "room_code": "31".repeat(16), "seat_order": [0, 1],
            "rules": {"game": "holdem", "path": "ordinary-funded-showdown-v1", "profile": "signed-rules-v1",
                      "button": 0, "small_blind": 1000, "big_blind": 2000, "buy_in_per_seat": 10000,
                      "bond_per_seat": 250000, "fee_reserve_per_seat": 0},
            "network": {"name": "bsv-testnet", "genesis": TESTNET_GENESIS,
                        "checkpoint": {"height": 1800000, "hash": "ab".repeat(32)}},
            "profile": ROOM_PROFILE,
            "poker_contract": {"contract": "4thgraph.poker", "version": 1, "manifest_sha256": "cd".repeat(32)}
        })
    }

    fn roster() -> Value {
        let x = "79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798";
        json!([
            {"seat": 0, "endpoint": "127.0.0.1:1000", "identity_key": format!("02{x}"), "certificate_sha256": "21".repeat(32)},
            {"seat": 1, "endpoint": "100.64.0.2:1000", "identity_key": format!("03{x}"), "certificate_sha256": "43".repeat(32)}
        ])
    }

    fn receipt(terms: Value, roster: Value) -> (Value, Value) {
        let setup = json!({"terms": terms, "roster": roster});
        let commitment = format!("{:x}", Sha256::digest(serde_json::to_vec(&setup).unwrap()));
        (
            json!({"operation": "room-status", "room_commitment": commitment}),
            json!({"status": "room_confirmed", "commitment": commitment,
                "terms": setup["terms"], "roster": setup["roster"]}),
        )
    }

    #[test]
    fn status_rejects_digest_or_roster_changes_and_exposes_no_roster() {
        let (request, response) = receipt(plan(), roster());
        let result = dispatch(request.clone(), |approved| {
            assert_eq!(approved, &request);
            Ok(response.clone())
        })
        .unwrap();
        assert_eq!(
            result,
            json!({"status": "room_confirmed", "commitment": request["room_commitment"],
                                  "seat_count": 2, "funding_authorized": false})
        );

        let mut tampered = response;
        tampered["terms"]["room_code"] = json!("32".repeat(16));
        assert!(dispatch(request, |_| Ok(tampered)).is_err());

        let mut duplicate = roster();
        duplicate[1]["endpoint"] = duplicate[0]["endpoint"].clone();
        let (request, response) = receipt(plan(), duplicate);
        assert!(dispatch(request, |_| Ok(response)).is_err());
    }

    #[test]
    fn create_checks_exact_pins_and_never_requests_extra_material() {
        let request = json!({"operation": "create-invite", "seats": 2, "checkpoint_height": 1800000,
                             "checkpoint_hash": "ab".repeat(32), "manifest_sha256": "cd".repeat(32)});
        let response = json!({"status": "invitation_created", "terms": plan()});
        assert_eq!(
            dispatch(request.clone(), |approved| {
                assert_eq!(approved, &request);
                Ok(response.clone())
            })
            .unwrap(),
            response
        );

        let mut different = response;
        different["terms"]["network"]["checkpoint"]["height"] = json!(1800001);
        assert!(dispatch(request.clone(), |_| Ok(different)).is_err());

        let mut extra = request;
        extra["fee"] = json!(0);
        assert!(dispatch(extra, |_| panic!("invalid request reached host")).is_err());
    }

    #[test]
    fn viewer_policy_is_optional_but_bound_to_the_canonical_commitment() {
        let (private_request, _) = receipt(plan(), roster());
        let mut public_terms = plan();
        public_terms["allow_viewers"] = json!(true);
        let (public_request, mut public_response) = receipt(public_terms, roster());
        assert_ne!(
            private_request["room_commitment"],
            public_request["room_commitment"]
        );
        let status = dispatch(public_request.clone(), |_| Ok(public_response.clone())).unwrap();
        assert_eq!(status["allow_viewers"], true);

        public_response["terms"]
            .as_object_mut()
            .unwrap()
            .remove("allow_viewers");
        assert!(dispatch(public_request, |_| Ok(public_response)).is_err());
    }

    #[test]
    fn invite_rejects_non_boolean_policy_and_mismatched_terms() {
        let mut request = json!({"operation": "create-invite", "seats": 2, "checkpoint_height": 1800000,
                                 "checkpoint_hash": "ab".repeat(32), "manifest_sha256": "cd".repeat(32)});
        let private = json!({"status": "invitation_created", "terms": plan()});
        let mut public = private.clone();
        public["terms"]["allow_viewers"] = json!(true);
        request["allow_viewers"] = json!(true);
        assert!(dispatch(request.clone(), |_| Ok(private.clone())).is_err());
        assert_eq!(
            dispatch(request.clone(), |_| Ok(public.clone())).unwrap(),
            public
        );

        request["allow_viewers"] = json!(false);
        let mut noncanonical = private.clone();
        noncanonical["terms"]["allow_viewers"] = json!(false);
        assert!(dispatch(request.clone(), |_| Ok(noncanonical)).is_err());
        assert!(dispatch(request.clone(), |_| Ok(private)).is_ok());

        request["allow_viewers"] = json!("true");
        assert!(dispatch(request, |_| panic!("invalid request reached host")).is_err());
    }
}
