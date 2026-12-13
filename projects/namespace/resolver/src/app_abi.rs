//! YNS application reactor. The host owns the write before an operation call.

use crate::{run, Request};
use serde_json::{json, Value};
use std::cell::RefCell;

const MAX_PAYLOAD: usize = 8 * 1024 * 1024;

struct Arena {
    input: Vec<u8>,
    output: Vec<u8>,
}

thread_local! {
    static ARENA: RefCell<Arena> = const { RefCell::new(Arena {
        input: Vec::new(),
        output: Vec::new(),
    }) };
}

/// A successful allocation replaces any pending request.
#[no_mangle]
pub extern "C" fn abi_buffer(length: u32) -> u32 {
    ARENA.with(|arena| {
        let mut arena = arena.borrow_mut();
        arena.input.clear();
        arena.output.clear();
        if length == 0 || length as usize > MAX_PAYLOAD {
            return 0;
        }
        arena.input.resize(length as usize, 0);
        arena.input.as_mut_ptr() as u32
    })
}

fn error(code: &str, detail: String) -> Value {
    json!({"status": "error", "code": code, "detail": detail})
}

fn dispatch(length: u32, matches_entry: impl FnOnce(&Request) -> bool) -> u64 {
    ARENA.with(|arena| {
        let mut arena = arena.borrow_mut();
        let input = std::mem::take(&mut arena.input);
        let result = if length == 0 || length as usize != input.len() {
            error(
                "invalid_request",
                "request length does not match abi_buffer".into(),
            )
        } else {
            match serde_json::from_slice(&input) {
                Ok(request) if matches_entry(&request) => match run(request) {
                    Ok(value) => json!({"status": "ok", "value": value}),
                    Err(detail) => error("rejected", detail),
                },
                Ok(_) => error(
                    "wrong_operation",
                    "command does not match the WASM export".into(),
                ),
                Err(failure) => error("invalid_request", failure.to_string()),
            }
        };
        let encoded = serde_json::to_vec(&result).expect("JSON value can be encoded");
        arena.output = if encoded.len() <= MAX_PAYLOAD {
            encoded
        } else {
            br#"{"status":"error","code":"response_limit","detail":"response exceeds ABI limit"}"#
                .to_vec()
        };
        (u64::from(arena.output.as_ptr() as u32) << 32) | arena.output.len() as u64
    })
}

macro_rules! endpoint {
    ($name:ident, $request:pat) => {
        #[no_mangle]
        pub extern "C" fn $name(length: u32) -> u64 {
            dispatch(length, |request| matches!(request, $request))
        }
    };
}

endpoint!(replay_state, Request::Replay { .. });
endpoint!(prepare_state_transition, Request::Prepare { .. });
endpoint!(prove_name, Request::Prove { .. });
endpoint!(prove_name_snapshot, Request::ProveSnapshot { .. });
endpoint!(verify_name, Request::Verify { .. });
endpoint!(prove_delegation, Request::ProveDelegation { .. });
endpoint!(verify_delegation, Request::VerifyDelegation { .. });
endpoint!(prove_leased_zone, Request::ProveLeasedZone { .. });
endpoint!(verify_leased_zone, Request::VerifyLeasedZone { .. });
endpoint!(prove_zone_record, Request::ProveZoneRecord { .. });
endpoint!(verify_zone_record, Request::VerifyZoneRecord { .. });
endpoint!(dns_zone_commitment, Request::DnsZoneCommitment { .. });
endpoint!(prove_dns_zone, Request::ProveDnsZone { .. });
endpoint!(verify_dns_zone, Request::VerifyDnsZone { .. });
endpoint!(prove_spend_checkpoint, Request::ProveSpendCheckpoint { .. });
endpoint!(verify_spend_checkpoint, Request::VerifySpendCheckpoint { .. });
endpoint!(synchronize_state, Request::Synchronize { .. });
endpoint!(prepare_query_receipt, Request::PrepareQuery { .. });
endpoint!(verify_query_receipt, Request::VerifyQuery { .. });
endpoint!(zone_root, Request::ZoneRoot { .. });
endpoint!(wrap_update_btp, Request::WrapUpdateBtp { .. });
endpoint!(unwrap_update_btp, Request::UnwrapUpdateBtp { .. });
endpoint!(export_beef, Request::ExportBeef { .. });
endpoint!(verify_beef, Request::VerifyBeef { .. });
