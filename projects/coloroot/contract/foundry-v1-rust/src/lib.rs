//! Coloroot CR03 template-only guest, using the shared Rust project-contract SDK.
use bsv_script_lab_local_sdk::contract_abi::{
    reactor, template_only, Request, Response, TemplateRequest,
};
use k256::PublicKey;

const TEMPLATE: &str = "coloroot-cr03@0.1.4";
const HOLDER_START: usize = 105;
const HOLDER_END: usize = HOLDER_START + 33;
const SUPPLY: u64 = 10_000;
const LOCK: &[u8] = include_bytes!(env!("COLOROOT_CR03_FORTH_LOCK"));

fn valid_holder(holder: &[u8]) -> bool {
    holder.len() == HOLDER_END - HOLDER_START
        && matches!(holder[0], 2 | 3)
        && PublicKey::from_sec1_bytes(holder).is_ok()
}

fn recognize_output(request: &Request, lock: &[u8]) -> Response {
    if LOCK.len() <= HOLDER_END {
        return invalid_template();
    }
    if !request
        .prevout
        .amount
        .is_some_and(|amount| (1..=SUPPLY).contains(&amount))
        || lock.len() != LOCK.len()
        || lock[..HOLDER_START] != LOCK[..HOLDER_START]
        || lock[HOLDER_END..] != LOCK[HOLDER_END..]
    {
        return Response::status("NoMatch");
    }
    let holder = &lock[HOLDER_START..HOLDER_END];
    if !valid_holder(holder) {
        return Response::status("NoMatch");
    }
    Response::matched(holder.to_vec())
}

fn invalid_template() -> Response {
    Response::fail("InvalidTemplate", "invalid CR03 template configuration")
}

#[no_mangle]
pub extern "C" fn abi_buffer(length: u32) -> u32 {
    reactor::buffer(length)
}

#[no_mangle]
pub extern "C" fn recognize(length: u32) -> u64 {
    reactor::run(length, |request| {
        template_only(request, false, recognize_output)
    })
}

#[no_mangle]
pub extern "C" fn prepare_spend(length: u32) -> u64 {
    reactor::run(length, |request| {
        template_only(request, true, recognize_output)
    })
}

#[no_mangle]
pub extern "C" fn build_script_sig(length: u32) -> u64 {
    reactor::run(length, |request| {
        template_only(request, true, recognize_output)
    })
}

#[no_mangle]
pub extern "C" fn build_script_pubkey(length: u32) -> u64 {
    reactor::run(length, |request: TemplateRequest| {
        if LOCK.len() <= HOLDER_END {
            return invalid_template();
        }
        if request.template != TEMPLATE {
            return Response::fail("UnknownTemplate", "unapproved template");
        }
        let holder = match request.params.get("holder") {
            Some(holder) if valid_holder(&holder.0) => &holder.0,
            _ => {
                return Response::fail(
                    "InvalidParameters",
                    "holder must encode a compressed secp256k1 point",
                )
            }
        };
        if request.params.len() != 1 {
            return Response::fail("InvalidParameters", "expected exactly the declared fields");
        }
        let mut lock = LOCK.to_vec();
        lock[HOLDER_START..HOLDER_END].copy_from_slice(holder);
        Response::built(lock)
    })
}
