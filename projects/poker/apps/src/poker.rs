use crate::{AppError, lowercase_hash};
use serde::Deserialize;
use serde_json::Value;

#[derive(Deserialize)]
#[serde(tag = "operation", rename_all = "kebab-case", deny_unknown_fields)]
enum Request {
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

pub(crate) fn dispatch(
    request: Value,
    host: impl FnOnce(&Value) -> Result<Value, AppError>,
) -> Result<Value, AppError> {
    let decoded: Request = serde_json::from_value(request.clone())
        .map_err(|_| AppError::request("invalid Poker request"))?;
    let (manifest_sha256, valid_context) = match &decoded {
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
}
