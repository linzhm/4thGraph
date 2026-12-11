use crate::{AppError, lowercase_hash};
use serde::Deserialize;
use serde_json::Value;

#[derive(Deserialize)]
#[serde(tag = "operation", rename_all = "kebab-case", deny_unknown_fields)]
enum Request {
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
}

pub(crate) fn dispatch(
    request: Value,
    host: impl FnOnce(&Value) -> Result<Value, AppError>,
) -> Result<Value, AppError> {
    let decoded: Request = serde_json::from_value(request.clone())
        .map_err(|_| AppError::request("invalid Poker request"))?;
    let (manifest_sha256, outpoint) = match &decoded {
        Request::LegalActions {
            manifest_sha256,
            outpoint,
        }
        | Request::BuildCandidate {
            manifest_sha256,
            outpoint,
            ..
        } => (manifest_sha256, outpoint),
    };
    if !lowercase_hash(manifest_sha256) || !outpoint.strip_suffix(":0").is_some_and(lowercase_hash)
    {
        return Err(AppError::request(
            "expected a manifest hash and canonical game outpoint",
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
