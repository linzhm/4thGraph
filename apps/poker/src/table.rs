//! Public comparison only. A matching digest does not admit or fund a seat.
use crate::{AppError, lowercase_hash};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
#[serde(tag = "operation")]
enum Request {
    #[serde(rename = "commit-table-v2")]
    Commit { table: Table },
    #[serde(rename = "prepare-call-v2")]
    Prepare { table: Table, initiator_seat: u8 },
}

// Field order is part of the compact JSON preimage. Seat index is array position.
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Table {
    table_id: String,
    manifest_sha256: String,
    call_profile_sha256: String,
    small_blind_sats: u64,
    big_blind_sats: u64,
    action_keys: [String; 2],
}

fn compressed(key: &str) -> bool {
    if key.len() != 66
        || !key.is_ascii()
        || !matches!(&key[..2], "02" | "03")
        || !lowercase_hash(&key[2..])
    {
        return false;
    }
    let bytes: [u8; 33] =
        std::array::from_fn(|i| u8::from_str_radix(&key[i * 2..i * 2 + 2], 16).unwrap());
    k256::PublicKey::from_sec1_bytes(&bytes).is_ok()
}

pub(super) fn commit(value: Value) -> Result<Value, AppError> {
    let request: Request = serde_json::from_value(value)
        .map_err(|_| AppError::request("expected an exact two-seat table"))?;
    let table = match &request {
        Request::Commit { table } | Request::Prepare { table, .. } => table,
    };
    if ![
        &table.table_id,
        &table.manifest_sha256,
        &table.call_profile_sha256,
    ]
    .iter()
    .all(|s| lowercase_hash(s) && s.bytes().any(|b| b != b'0'))
        || table.small_blind_sats == 0
        || table.big_blind_sats <= table.small_blind_sats
        || table.action_keys[0] == table.action_keys[1]
        || !table.action_keys.iter().all(|key| compressed(key))
    {
        return Err(AppError::request("invalid table terms or action keys"));
    }
    let encoded = serde_json::to_vec(&table).map_err(|_| AppError::request("table encoding"))?;
    let digest = Sha256::new()
        .chain_update(b"4thgraph.poker-room/2\0")
        .chain_update(encoded)
        .finalize();
    if let Request::Prepare { initiator_seat, .. } = request {
        if initiator_seat > 1 {
            return Err(AppError::request("invalid initiating seat"));
        }
        // App bytes only. The owner binds the Invocation and authenticated
        // endpoints separately. No session data belongs in the table hash.
        let mut bytes = b"4thgraph.poker-call/1\0".to_vec();
        bytes.extend_from_slice(&digest);
        bytes.push(initiator_seat);
        let hex: String = bytes.iter().map(|b| format!("{b:02x}")).collect();
        return Ok(
            json!({"request_hex":hex,"request_sha256":format!("{:x}", Sha256::digest(&bytes))}),
        );
    }
    Ok(json!({"schema":"4thgraph.poker-room/2","commitment":format!("{digest:x}")}))
}

#[cfg(test)]
mod tests {
    use super::*;
    fn request() -> Value {
        // Public curve points for encoding tests only.
        let x = "79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798";
        json!({"operation":"commit-table-v2","table":{
            "table_id":"11".repeat(32),"manifest_sha256":"22".repeat(32),
            "call_profile_sha256":"33".repeat(32),"small_blind_sats":5,"big_blind_sats":10,
            "action_keys":[format!("02{x}"),format!("03{x}")]}})
    }

    #[test]
    fn call_request_binds_initiator_and_reviewed_table() {
        let check = |v| super::super::dispatch(v, |_| panic!("no host call"));
        let mut input = request();
        input["operation"] = json!("prepare-call-v2");
        input["initiator_seat"] = json!(1);
        let result = check(input.clone()).unwrap();
        let commitment = "1ac48c751ca2ea4c824fe5aaba0fbf51896d75fe48ecc9772ff38ebc39cd10b9";
        assert_eq!(
            result,
            json!({
                "request_hex":format!("34746867726170682e706f6b65722d63616c6c2f3100{commitment}01"),
                "request_sha256":"8399b6e868510cd5793fc1af85cc9c8fae40a8085a922cb4c4bb5ac6945a14d2"
            })
        );
        input["initiator_seat"] = json!(0);
        assert_ne!(
            check(input.clone()).unwrap()["request_sha256"],
            result["request_sha256"]
        );
        for bad in [json!(2), json!(-1), json!(false), json!("0"), Value::Null] {
            input["initiator_seat"] = bad;
            assert!(check(input.clone()).is_err());
        }
        input["initiator_seat"] = json!(1);
        input["table"]["action_keys"]
            .as_array_mut()
            .unwrap()
            .reverse();
        assert_ne!(
            check(input.clone()).unwrap()["request_sha256"],
            result["request_sha256"]
        );
        input["invocation"] = json!("44".repeat(32));
        assert!(check(input).is_err());
    }

    #[test]
    fn ordered_table_only() {
        let check = |v| super::super::dispatch(v, |_| panic!("no host call"));
        let expected = check(request()).unwrap();
        assert_eq!(
            expected["commitment"],
            "1ac48c751ca2ea4c824fe5aaba0fbf51896d75fe48ecc9772ff38ebc39cd10b9"
        );
        for (field, value) in [
            ("table_id", json!("44".repeat(32))),
            ("manifest_sha256", json!("44".repeat(32))),
            ("call_profile_sha256", json!("44".repeat(32))),
            ("small_blind_sats", json!(4)),
            ("big_blind_sats", json!(11)),
        ] {
            let mut changed = request();
            changed["table"][field] = value;
            assert_ne!(check(changed).unwrap(), expected);
        }
        let mut swapped = request();
        swapped["table"]["action_keys"]
            .as_array_mut()
            .unwrap()
            .reverse();
        assert_ne!(check(swapped).unwrap(), expected);
        for field in ["endpoint", "pair_ref", "certificate_sha256", "wallet"] {
            let mut extra = request();
            extra["table"][field] = json!("unexpected");
            assert!(check(extra).is_err());
        }
        for key in [
            request()["table"]["action_keys"][0].clone(),
            json!("02".to_owned() + &"ff".repeat(32)),
        ] {
            let mut invalid = request();
            invalid["table"]["action_keys"][1] = key;
            assert!(check(invalid).is_err());
        }
    }
}
