//! Foundry application client. The transport owns process or IPC policy.

use serde::{de::DeserializeOwned, Deserialize, Serialize};
use serde_json::{json, Map, Value};
use std::fmt;

pub const VERSION: &str = "foundry.app/1";

pub type Object = Map<String, Value>;
pub type Result<T> = std::result::Result<T, Error>;

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
pub struct Error {
    pub code: String,
    pub message: String,
}

impl Error {
    fn local(code: &str, message: impl Into<String>) -> Self {
        Self {
            code: code.into(),
            message: message.into(),
        }
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}: {}", self.code, self.message)
    }
}

impl std::error::Error for Error {}

#[derive(Clone, Copy, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Operation {
    BuildLock,
    Recognize,
    Issue,
    Transfer,
    Receive,
    Verify,
    Freeze,
    Unfreeze,
    Burn,
    Seize,
}

#[derive(Clone, Copy, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Phase {
    Prepare,
    Assemble,
    Validate,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
pub struct Pin {
    pub protocol: String,
    pub profile_sha256: String,
    pub artifact_sha256: String,
    pub project_abi: String,
    pub contract_version: u32,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
pub struct Capability {
    pub operation: Operation,
    pub phase: Phase,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
pub struct Capabilities {
    pub pin: Pin,
    pub operations: Vec<Capability>,
    pub prepare_received_output: bool,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq)]
pub struct TemplateResult {
    pub operation: Operation,
    pub pin: Pin,
    pub status: String,
    pub original: Object,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq)]
pub struct Prepared {
    pub operation: Operation,
    pub pin: Pin,
    pub candidate: String,
    pub candidate_sha256: String,
    pub original: Object,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq)]
pub struct Assembled {
    pub preparation: Prepared,
    pub transaction: String,
    pub effects: Effects,
    pub original: Object,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
pub struct AcceptedOutput {
    pub outpoint: String,
    pub output_sha256: String,
    pub profile_sha256: String,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
pub struct OutputEffect {
    #[serde(flatten)]
    pub output: AcceptedOutput,
    pub units: String,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
pub struct Effects {
    pub consumed_outpoints: Vec<String>,
    pub minted_units: String,
    pub burned_units: String,
    pub outputs: Vec<OutputEffect>,
}

#[derive(Clone, Copy, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "kebab-case")]
pub enum Provenance {
    ScriptReplay,
    Proof,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
pub struct Inclusion {
    pub evidence: String,
    pub confirmations: Option<u64>,
}

#[derive(Clone, Copy, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum SpendStatus {
    Spent,
    Unspent,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
pub struct TipSpend {
    pub status: SpendStatus,
    pub tip_hash: String,
    pub source: String,
    pub evidence_id: String,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
pub struct Receipt {
    pub outpoint: String,
    pub output_sha256: Option<String>,
    pub units: Option<String>,
    pub provenance: Option<Provenance>,
    pub inclusion: Option<Inclusion>,
    pub spend: Option<TipSpend>,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum ReceiptPlan {
    ReuseVerifiedReceipt {
        output: AcceptedOutput,
        receipt_ref: String,
    },
    PrepareReceipt {
        output: AcceptedOutput,
        input_refs: Vec<String>,
    },
    MissingReceiptPrerequisite {
        output: AcceptedOutput,
        input_refs: Vec<String>,
    },
}

#[derive(Deserialize)]
struct Response {
    version: String,
    ok: bool,
    result: Option<Object>,
    error: Option<Error>,
}

/// Each call exchanges one UTF-8 JSON request and response with the host.
pub struct Client<T> {
    profile: String,
    transport: T,
}

impl<T> Client<T>
where
    T: Fn(&[u8]) -> std::result::Result<Vec<u8>, String>,
{
    pub fn new(profile: impl Into<String>, transport: T) -> Self {
        Self {
            profile: profile.into(),
            transport,
        }
    }

    fn call<R: DeserializeOwned>(&self, method: &str, input: Value) -> Result<R> {
        let request = json!({
            "version": VERSION, "profile": self.profile, "method": method, "input": input,
        });
        let wire = serde_json::to_vec(&request)
            .map_err(|error| Error::local("InvalidRequest", error.to_string()))?;
        let raw = (self.transport)(&wire).map_err(|error| Error::local("TransportError", error))?;
        let response: Response = serde_json::from_slice(&raw)
            .map_err(|error| Error::local("InvalidResponse", error.to_string()))?;
        if response.version != VERSION {
            return Err(Error::local(
                "InvalidResponse",
                "unexpected response version",
            ));
        }
        match (response.ok, response.result, response.error) {
            (true, Some(result), None) => serde_json::from_value(Value::Object(result))
                .map_err(|error| Error::local("InvalidResponse", error.to_string())),
            (false, None, Some(error)) if !error.code.is_empty() => Err(error),
            _ => Err(Error::local("InvalidResponse", "invalid response envelope")),
        }
    }

    pub fn capabilities(&self) -> Result<Capabilities> {
        self.call("capabilities", json!({}))
    }

    pub fn build_lock(&self, template: &str, params: Object) -> Result<TemplateResult> {
        self.call(
            "build_lock",
            json!({"template": template, "params": params}),
        )
    }

    pub fn recognize(&self, transaction: &str, vout: u32) -> Result<TemplateResult> {
        self.call(
            "recognize",
            json!({"transaction": transaction, "vout": vout}),
        )
    }

    pub fn prepare(&self, operation: Operation, intent: Object) -> Result<Prepared> {
        self.call("prepare", json!({"operation": operation, "intent": intent}))
    }

    pub fn assemble(&self, prepared: &Prepared, approvals: Object) -> Result<Assembled> {
        self.call(
            "assemble",
            json!({"prepared": prepared, "approvals": approvals}),
        )
    }

    pub fn validate(
        &self,
        operation: Operation,
        output: &AcceptedOutput,
        evidence: Object,
        expected_units: Option<&str>,
    ) -> Result<Receipt> {
        let mut input = json!({"operation": operation, "output": output, "evidence": evidence});
        if let Some(units) = expected_units {
            input["expected_units"] = json!(units);
        }
        self.call("validate", input)
    }

    pub fn prepare_received_output(&self, output: &AcceptedOutput) -> Result<ReceiptPlan> {
        self.call("prepare_received_output", json!({"output": output}))
    }
}
