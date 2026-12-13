//! Guest types for the existing 4thGraph WASI Preview 1 project-contract ABI.
//! This module does not use the wallet client or perform any signing.
use serde::{Deserialize, Deserializer, Serialize, Serializer};
use std::collections::BTreeMap;

#[derive(Debug, Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Request {
    pub prevout: Prevout,
    pub pubkey: HexBytes,
    pub transaction: Transaction,
    pub input_index: Option<i32>,
    pub path: String,
    pub chronicle_active: bool,
    pub prepared: Option<Prepared>,
    pub authorizations: Vec<HexBytes>,
}

#[derive(Debug, Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Prevout {
    pub outpoint: HexBytes,
    pub amount: Option<u64>,
    pub lock: Option<HexBytes>,
}

#[derive(Debug, Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Transaction {
    pub version: u32,
    pub inputs: Vec<Input>,
    pub outputs: Vec<Output>,
    pub locktime: u32,
}

#[derive(Debug, Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Input {
    pub outpoint: HexBytes,
    pub script: HexBytes,
    pub sequence: u32,
}

#[derive(Debug, Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Output {
    pub amount: u64,
    pub lock: HexBytes,
}

#[derive(Debug, Default, Deserialize, Serialize)]
#[serde(default, deny_unknown_fields)]
pub struct Prepared {
    pub candidate: HexBytes,
    pub outpoint: HexBytes,
    pub input_index: i32,
    pub path: String,
    pub mode: u32,
    pub preimage: HexBytes,
    pub digest: HexBytes,
    #[serde(skip_serializing_if = "is_false")]
    pub companion: bool,
}

fn is_false(value: &bool) -> bool {
    !value
}

#[derive(Debug, Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct TemplateRequest {
    pub template: String,
    pub params: BTreeMap<String, HexBytes>,
}

#[derive(Debug, Default)]
pub struct HexBytes(pub Vec<u8>);

impl<'de> Deserialize<'de> for HexBytes {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let value = Option::<String>::deserialize(deserializer)?;
        hex::decode(value.unwrap_or_default())
            .map(Self)
            .map_err(serde::de::Error::custom)
    }
}

impl Serialize for HexBytes {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.serialize_str(&hex::encode(&self.0))
    }
}

#[derive(Debug, Serialize)]
pub struct Response {
    pub status: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub detail: Option<&'static str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub parameters: Option<HexBytes>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub script_pubkey: Option<HexBytes>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub prepared: Option<Prepared>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub script_sig: Option<HexBytes>,
}

impl Response {
    pub fn status(status: &'static str) -> Self {
        Self {
            status,
            detail: None,
            parameters: None,
            script_pubkey: None,
            prepared: None,
            script_sig: None,
        }
    }

    pub fn fail(status: &'static str, detail: &'static str) -> Self {
        Self {
            detail: Some(detail),
            ..Self::status(status)
        }
    }

    pub fn matched(parameters: Vec<u8>) -> Self {
        Self {
            parameters: Some(HexBytes(parameters)),
            ..Self::status("Match")
        }
    }

    pub fn built(script: Vec<u8>) -> Self {
        Self {
            script_pubkey: Some(HexBytes(script)),
            ..Self::status("Built")
        }
    }
}

impl Request {
    pub fn prevout_lock(&self) -> Result<&[u8], Response> {
        if self.prevout.outpoint.0.len() == 36 && self.prevout.amount.is_some() {
            if let Some(lock) = &self.prevout.lock {
                return Ok(&lock.0);
            }
        }
        Err(Response::fail(
            "MissingContext",
            "actual prevout outpoint, amount, and lock are required",
        ))
    }
}

/// Dispatch required methods for a profile whose manifest declares no spend paths.
pub fn template_only(
    request: Request,
    spend: bool,
    recognize: impl FnOnce(&Request, &[u8]) -> Response,
) -> Response {
    let lock = match request.prevout_lock() {
        Ok(lock) => lock,
        Err(error) => return error,
    };
    if spend
        && (!request.input_index.is_some_and(|i| i >= 0) || request.transaction.inputs.is_empty())
    {
        return Response::fail(
            "MissingContext",
            "spend requires a candidate and input index",
        );
    }
    let result = recognize(&request, lock);
    if spend && result.status == "Match" {
        Response::fail("UnsupportedPath", "template package has no spend paths")
    } else {
        result
    }
}

/// Memory framing for a caller that initializes a fresh module and invokes one method.
#[cfg(target_arch = "wasm32")]
pub mod reactor {
    use super::Response;
    use serde::de::DeserializeOwned;
    use std::cell::RefCell;

    const MAX_PAYLOAD: usize = 8 * 1024 * 1024;
    thread_local! {
        static INPUT: RefCell<Vec<u8>> = const { RefCell::new(Vec::new()) };
        static OUTPUT: RefCell<Vec<u8>> = const { RefCell::new(Vec::new()) };
    }

    /// The guest owns the buffer. The host writes exactly `length` bytes at the returned offset.
    pub fn buffer(length: u32) -> u32 {
        let length = length as usize;
        if length == 0 || length > MAX_PAYLOAD {
            return 0;
        }
        INPUT.with(|input| {
            let mut input = input.borrow_mut();
            input.resize(length, 0);
            input.as_mut_ptr() as u32
        })
    }

    /// Decode one request and return the owned response pointer and length in one i64.
    /// The response is readable until the next encoded result.
    pub fn run<T: DeserializeOwned>(length: u32, entry: impl FnOnce(T) -> Response) -> u64 {
        let request = INPUT.with(|input| {
            let input = input.borrow();
            (length != 0 && input.len() == length as usize)
                .then(|| serde_json::from_slice(&input).ok())
                .flatten()
        });
        let response = match request {
            Some(request) => entry(request),
            None => Response::fail("InvalidRequest", "invalid JSON request"),
        };
        OUTPUT.with(|output| {
            let mut output = output.borrow_mut();
            *output = match serde_json::to_vec(&response) {
                Ok(bytes) if bytes.len() <= MAX_PAYLOAD => bytes,
                _ => br#"{"status":"InvalidResult","detail":"invalid or oversized ABI result"}"#
                    .to_vec(),
            };
            u64::from(output.as_ptr() as u32) << 32 | output.len() as u64
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{json, to_value};

    #[test]
    fn response_preserves_prepared_context_and_empty_witness() {
        let mut response = Response::status("Prepared");
        let mut prepared = Prepared {
            candidate: HexBytes(vec![0xff]),
            outpoint: HexBytes(vec![0; 36]),
            input_index: 2,
            path: "test".to_string(),
            mode: 65,
            preimage: HexBytes(vec![0xaa]),
            digest: HexBytes(vec![0xbb]),
            companion: false,
        };
        let expected = json!({
            "candidate": "ff", "outpoint": "00".repeat(36), "input_index": 2,
            "path": "test", "mode": 65, "preimage": "aa", "digest": "bb"
        });
        assert_eq!(to_value(&prepared).unwrap(), expected);
        prepared.companion = true;
        response.prepared = Some(prepared);
        let mut expected = expected;
        expected["companion"] = json!(true);
        assert_eq!(
            to_value(response).unwrap(),
            json!({"status":"Prepared", "prepared": expected})
        );

        let mut assembled = Response::status("Built");
        assert_eq!(to_value(&assembled).unwrap(), json!({"status":"Built"}));
        assembled.script_sig = Some(HexBytes(vec![]));
        assert_eq!(
            to_value(assembled).unwrap(),
            json!({"status":"Built", "script_sig":""})
        );
    }
}
