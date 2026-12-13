//! Inert OP_RETURN example; never creates a spendable output.
use bsv_script_lab_local_sdk::contract_abi::{
    reactor, template_only, Request, Response, TemplateRequest,
};

const TEMPLATE: &str = "sdk-abi-fixture@1.0.0";

#[no_mangle]
pub extern "C" fn abi_buffer(length: u32) -> u32 {
    reactor::buffer(length)
}

fn recognize_output(request: &Request, lock: &[u8]) -> Response {
    if request.prevout.amount == Some(0) && lock.len() == 4 && lock.starts_with(&[0x6a, 2]) {
        Response::matched(lock[2..].to_vec())
    } else {
        Response::status("NoMatch")
    }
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
        if request.template != TEMPLATE {
            return Response::fail("UnknownTemplate", "unapproved template");
        }
        if request.params.len() != 1 {
            return Response::fail("InvalidParameters", "expected exactly the declared fields");
        }
        match request.params.get("tag") {
            Some(tag) if tag.0.len() == 2 => {
                Response::built([&[0x6a, 2], tag.0.as_slice()].concat())
            }
            _ => Response::fail("InvalidParameters", "missing or incorrectly sized field"),
        }
    })
}
