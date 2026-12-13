#[path = "table.rs"]
mod table;
use crate::{AppError, lowercase_hash};
#[path = "entry.rs"]
mod entry;
use serde::Deserialize;
use serde_json::Value;

#[derive(Deserialize)]
#[serde(tag = "operation", rename_all = "kebab-case", deny_unknown_fields)]
enum Request {
    ViewTable {
        room_commitment: String,
    },
    ContinueRoom {
        manifest_sha256: String,
        room_commitment: String,
    },
    LegalActions {
        manifest_sha256: String,
        outpoint: String,
    },
    BuildCandidate {
        manifest_sha256: String,
        outpoint: String,
        #[serde(rename = "move")]
        action: String,
        total_sats: u64,
    },
    SubmitRaise {
        manifest_sha256: String,
        outpoint: String,
        total_sats: u64,
        candidate_sha256: String,
    },
}

fn valid_public_view(view: &Value) -> bool {
    let Some(fields) = view.as_object() else {
        return false;
    };
    let Some(seats) = fields
        .get("seat_count")
        .and_then(Value::as_u64)
        .filter(|seats| (2..=6).contains(seats))
    else {
        return false;
    };
    let board_len = match view["street"].as_str() {
        Some("preflop") => 0,
        Some("flop") => 3,
        Some("turn") => 4,
        Some("river") => 5,
        _ => return false,
    };
    fields.len() == 7
        && view["sequence"].as_u64().is_some()
        && view["price"].as_u64().is_some()
        && fields
            .get("seat_to_act")
            .is_some_and(|seat| seat.is_null() || seat.as_u64().is_some_and(|seat| seat < seats))
        && view["board"].as_array().is_some_and(|board| {
            board.len() == board_len
                && board
                    .iter()
                    .all(|card| card.as_u64().is_some_and(|card| card < 52))
        })
        && view["wagers"].as_array().is_some_and(|wagers| {
            wagers.len() == seats as usize && wagers.iter().all(|wager| wager.as_u64().is_some())
        })
}

fn view_table(
    request: &Value,
    room_commitment: &str,
    host: impl FnOnce(&Value) -> Result<Value, AppError>,
) -> Result<Value, AppError> {
    if !lowercase_hash(room_commitment) {
        return Err(AppError::request("invalid room commitment"));
    }
    let response = host(request)?;
    if response.as_object().is_none_or(|fields| fields.len() != 3)
        || response["operation"] != "view-table"
        || response["room_commitment"].as_str() != Some(room_commitment)
        || !valid_public_view(&response["view"])
    {
        return Err(AppError::host("invalid public table snapshot"));
    }
    Ok(response)
}

pub(crate) fn dispatch(
    request: Value,
    host: impl FnOnce(&Value) -> Result<Value, AppError>,
) -> Result<Value, AppError> {
    if matches!(request["operation"].as_str(), Some("commit-table-v2" | "prepare-call-v2")) {
        return table::commit(request);
    }
    if request["operation"] == "local-entry" {
        return entry::receive(&request);
    }
    let decoded: Request = serde_json::from_value(request.clone())
        .map_err(|_| AppError::request("invalid Poker request"))?;
    let (manifest_sha256, valid_context) = match &decoded {
        Request::ViewTable { room_commitment } => {
            return view_table(&request, room_commitment, host);
        }
        Request::ContinueRoom {
            manifest_sha256,
            room_commitment,
        } => (manifest_sha256, lowercase_hash(room_commitment)),
        Request::LegalActions {
            manifest_sha256,
            outpoint,
        }
        | Request::BuildCandidate {
            manifest_sha256,
            outpoint,
            ..
        }
        | Request::SubmitRaise {
            manifest_sha256,
            outpoint,
            ..
        } => (
            manifest_sha256,
            outpoint.strip_suffix(":0").is_some_and(lowercase_hash),
        ),
    };
    if !lowercase_hash(manifest_sha256) || !valid_context {
        return Err(AppError::request(
            "expected a manifest hash and canonical room commitment or game outpoint",
        ));
    }
    if let Request::BuildCandidate {
        action, total_sats, ..
    } = &decoded
        && (action != "raise_to" || *total_sats == 0)
    {
        return Err(AppError::request(
            "expected raise_to with positive integer satoshis",
        ));
    }
    if let Request::SubmitRaise {
        total_sats,
        candidate_sha256,
        ..
    } = &decoded
        && (*total_sats == 0 || !lowercase_hash(candidate_sha256))
    {
        return Err(AppError::request(
            "expected a positive raise and an unsigned candidate digest",
        ));
    }

    let response = host(&request)?;
    if request
        .as_object()
        .expect("validated Poker request")
        .iter()
        .any(|(name, value)| response.get(name) != Some(value))
        || !response.get("view").is_some_and(Value::is_object)
    {
        return Err(AppError::new(
            "host_mismatch",
            "Poker host response differs from the requested action or context",
        ));
    }
    if matches!(decoded, Request::ContinueRoom { .. })
        && response["view"] != serde_json::json!({"status":"continuing","backend":"fixture"})
    {
        return Err(AppError::host(
            "host did not confirm local fixture continuation",
        ));
    }
    if matches!(decoded, Request::SubmitRaise { .. })
        && response["view"] != serde_json::json!({"status":"accepted","backend":"fixture"})
    {
        return Err(AppError::host(
            "host did not accept the fixture opening raise",
        ));
    }
    Ok(response)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn request(operation: &str) -> Value {
        json!({"operation": operation, "manifest_sha256": "ab".repeat(32),
                "outpoint": format!("{}:0", "cd".repeat(32))})
    }

    #[test]
    fn returns_bound_legal_actions_and_candidate_views() {
        for operation in ["legal-actions", "build-candidate"] {
            let mut request = request(operation);
            if operation == "build-candidate" {
                request["move"] = json!("raise_to");
                request["total_sats"] = json!(5873);
            }
            let reply = dispatch(request.clone(), |outgoing| {
                assert_eq!(outgoing, &request);
                let mut reply = outgoing.clone();
                reply["view"] = json!({"successor": "mock-only"});
                Ok(reply)
            })
            .unwrap();
            assert_eq!(reply["view"]["successor"], "mock-only");
        }
    }

    #[test]
    fn rejects_unbound_replies() {
        let request = request("legal-actions");
        for field in ["operation", "outpoint", "manifest_sha256"] {
            let error = dispatch(request.clone(), |outgoing| {
                let mut reply = outgoing.clone();
                reply["view"] = json!({});
                reply[field] = Value::Null;
                Ok(reply)
            })
            .unwrap_err();
            assert_eq!((error.code.as_str(), error.status), ("host_mismatch", 502));
            assert_eq!(
                error.message,
                "Poker host response differs from the requested action or context"
            );
        }
    }

    #[test]
    fn room_continuation_is_bound_to_the_live_receipt_and_fixture_backend() {
        let request = json!({"operation":"continue-room", "manifest_sha256":"ab".repeat(32),
                             "room_commitment":"cd".repeat(32)});
        let hosted = |request: &Value| {
            let mut response = request.clone();
            response["view"] = json!({"status":"continuing","backend":"fixture"});
            Ok(response)
        };
        assert!(dispatch(request.clone(), hosted).is_ok());
        assert!(
            dispatch(request, |request| {
                let mut response = hosted(request)?;
                response["view"]["backend"] = json!("testnet");
                Ok(response)
            })
            .is_err()
        );
    }

    #[test]
    fn rejects_extra_authority_and_noncanonical_outpoints_before_callback() {
        for (name, invalid) in [
            ("auth", json!("not allowed")),
            ("outpoint", json!("bb:0")),
            ("outpoint", json!(format!("{}:00", "cd".repeat(32)))),
            ("manifest_sha256", json!("AB".repeat(32))),
        ] {
            let mut request = request("legal-actions");
            request[name] = invalid;
            let error = dispatch(request, |_| {
                panic!("dispatch must reject before calling host")
            })
            .unwrap_err();
            assert_eq!(error.code, "invalid_request");
        }
    }

    fn table_snapshot() -> (Value, Value) {
        let request = json!({"operation": "view-table", "room_commitment": "ab".repeat(32)});
        let mut reply = request.clone();
        reply["view"] = json!({"seat_count": 2, "sequence": 0, "street": "flop",
            "board": [0, 32, 51], "seat_to_act": null, "price": 0, "wagers": [0, 0]});
        (request, reply)
    }

    #[test]
    fn viewer_rejects_private_or_invalid_snapshots() {
        let (request, reply) = table_snapshot();
        assert_eq!(
            dispatch(request.clone(), |_| Ok(reply.clone())).unwrap(),
            reply
        );

        let mut extra = reply.clone();
        extra["raw_transaction"] = json!("private");
        assert!(dispatch(request.clone(), |_| Ok(extra)).is_err());

        for (field, invalid) in [
            ("hole_cards", json!([5, 42])),
            ("seat_count", json!(7)),
            ("sequence", json!(-1)),
            ("street", json!("turn")),
            ("board", json!([0, 32, 52])),
            ("seat_to_act", json!(2)),
            ("price", json!(false)),
            ("wagers", json!([0, 0, 1])),
        ] {
            let mut invalid_reply = reply.clone();
            invalid_reply["view"][field] = invalid;
            assert!(
                dispatch(request.clone(), |_| Ok(invalid_reply)).is_err(),
                "{field}"
            );
        }

        let mut missing = reply.clone();
        missing["view"]
            .as_object_mut()
            .unwrap()
            .remove("seat_to_act");
        assert!(dispatch(request.clone(), |_| Ok(missing)).is_err());
        let mut different_room = reply;
        different_room["room_commitment"] = json!("cd".repeat(32));
        assert!(dispatch(request, |_| Ok(different_room)).is_err());
    }

    #[test]
    fn viewer_requires_only_a_canonical_room_commitment() {
        let (request, _) = table_snapshot();
        for (field, invalid) in [
            ("seat", json!(0)),
            ("room_commitment", json!("AB".repeat(32))),
        ] {
            let mut invalid_request = request.clone();
            invalid_request[field] = invalid;
            let error =
                dispatch(invalid_request, |_| panic!("invalid request reached host")).unwrap_err();
            assert_eq!(error.code, "invalid_request");
        }
    }
}
