use bsv_script_lab_local_sdk::foundry::{
    AcceptedOutput, Capability, Client, Object, Operation, Phase, ReceiptPlan, VERSION,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::io::Write;
use std::path::Path;
use std::process::{Command, Stdio};

#[derive(Deserialize)]
struct Case {
    profile: String,
    approvals: Object,
    evidence: Object,
    issue_intent: Object,
    burn_intent: Object,
    issued_output: AcceptedOutput,
    change_output: AcceptedOutput,
    issue_transaction: String,
    burn_transaction: String,
    build_lock_input: TemplateInput,
}

#[derive(Deserialize)]
struct TemplateInput {
    template: String,
    params: Object,
}

fn fixture_transport(request: &[u8]) -> Result<Vec<u8>, String> {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let python = std::env::var_os("FOUNDRY_APP_PYTHON").unwrap_or_else(|| "python3".into());
    let mut child = Command::new(python)
        .current_dir(root)
        .env("PYTHONPATH", "src:.")
        .arg("-B")
        .arg("sdk/interop/foundry-app/fixture_host.py")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|error| error.to_string())?;
    child
        .stdin
        .take()
        .ok_or("could not open fixture stdin")?
        .write_all(request)
        .map_err(|error| error.to_string())?;
    let output = child
        .wait_with_output()
        .map_err(|error| error.to_string())?;
    if !output.status.success() {
        return Err(String::from_utf8_lossy(&output.stderr).into_owned());
    }
    Ok(output.stdout)
}

#[test]
fn rust_client_runs_shared_inert_cctp_case() {
    let case: Case =
        serde_json::from_str(include_str!("../../interop/foundry-app/cctp-case.json")).unwrap();
    let client = Client::new(case.profile, fixture_transport);

    let capabilities = client.capabilities().unwrap();
    assert!(capabilities.prepare_received_output);
    assert!(capabilities.operations.contains(&Capability {
        operation: Operation::Issue,
        phase: Phase::Prepare,
    }));

    let issue = client.prepare(Operation::Issue, case.issue_intent).unwrap();
    assert_eq!(issue.pin, capabilities.pin);
    assert_eq!(
        issue.original["approval_ref"],
        case.approvals["fixture_ref"]
    );
    let issued = client.assemble(&issue, case.approvals.clone()).unwrap();
    assert_eq!(issued.transaction, case.issue_transaction);
    assert_eq!(issued.effects.minted_units, "100");
    assert_eq!(issued.effects.burned_units, "0");
    assert_eq!(issued.effects.outputs.len(), 1);
    assert_eq!(issued.effects.outputs[0].output, case.issued_output);
    assert_eq!(issued.effects.outputs[0].units, "100");

    let burn = client.prepare(Operation::Burn, case.burn_intent).unwrap();
    let mut mismatched = burn.clone();
    mismatched.candidate_sha256 = "00".repeat(32);
    assert_eq!(
        client
            .assemble(&mismatched, case.approvals.clone())
            .unwrap_err()
            .code,
        "CandidateMismatch"
    );
    let burned = client.assemble(&burn, case.approvals).unwrap();
    assert_eq!(burned.transaction, case.burn_transaction);
    assert_eq!(burned.effects.minted_units, "0");
    assert_eq!(burned.effects.burned_units, "40");
    assert_eq!(
        burned.effects.consumed_outpoints,
        [case.issued_output.outpoint]
    );
    assert_eq!(burned.effects.outputs.len(), 1);
    assert_eq!(burned.effects.outputs[0].output, case.change_output);
    assert_eq!(burned.effects.outputs[0].units, "60");

    let built = client
        .build_lock(
            &case.build_lock_input.template,
            case.build_lock_input.params,
        )
        .unwrap();
    assert_eq!(built.status, "Built");
    assert_eq!(built.original["script_pubkey"], "6a");
    let recognition = client.recognize(&burned.transaction, 0).unwrap();
    assert_eq!(recognition.status, "Match");
    assert_eq!(
        recognition.original["outpoint"],
        case.change_output.outpoint
    );

    for operation in [Operation::Receive, Operation::Verify] {
        let receipt = client
            .validate(
                operation,
                &case.change_output,
                case.evidence.clone(),
                Some("60"),
            )
            .unwrap();
        assert_eq!(receipt.outpoint, case.change_output.outpoint);
        assert_eq!(
            receipt.output_sha256.as_deref(),
            Some(case.change_output.output_sha256.as_str())
        );
        assert_eq!(receipt.units.as_deref(), Some("60"));
        assert!(
            receipt.provenance.is_none() && receipt.inclusion.is_none() && receipt.spend.is_none()
        );
    }
    assert_eq!(
        client.prepare_received_output(&case.change_output).unwrap(),
        ReceiptPlan::PrepareReceipt {
            input_refs: vec![format!("local:{}", case.change_output.outpoint)],
            output: case.change_output,
        }
    );

    for operation in [Operation::Transfer, Operation::Freeze, Operation::Unfreeze] {
        assert_eq!(
            client.prepare(operation, Object::new()).unwrap_err().code,
            "UnsupportedCapability"
        );
    }
}

#[test]
fn rust_client_rejects_invalid_envelopes_and_preserves_host_errors() {
    let client = Client::new("approved-profile", |wire: &[u8]| {
        let request: Value = serde_json::from_slice(wire).unwrap();
        assert_eq!(
            request,
            json!({
                "version": VERSION, "profile": "approved-profile", "method": "capabilities", "input": {},
            })
        );
        Ok(br#"{"version":"foundry.app/1","ok":false,"error":{"code":"AdapterNotProvided","message":"test host error"}}"#.to_vec())
    });
    let error = client.capabilities().unwrap_err();
    assert_eq!(error.code, "AdapterNotProvided");
    assert_eq!(error.message, "test host error");
    let client = Client::new("approved-profile", |_: &[u8]| {
        Ok(br#"{"version":"other","ok":true,"result":{}}"#.to_vec())
    });
    assert_eq!(client.capabilities().unwrap_err().code, "InvalidResponse");
}
