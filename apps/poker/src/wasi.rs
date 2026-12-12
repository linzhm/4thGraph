use crate::AppError;
use serde_json::{Value, json};
use std::net::Ipv4Addr;
use wasip2::http::{outgoing_handler, types::*};
use wasip2::io::streams::StreamError;

const BODY_LIMIT: usize = 16 * 1024;
const STREAM_CHUNK: usize = 4096;

fn json_fields() -> Fields {
    Fields::from_list(&[("content-type".into(), b"application/json".to_vec())])
        .expect("valid JSON content type")
}

fn read_json(body: IncomingBody) -> Result<Value, AppError> {
    let stream = body
        .stream()
        .map_err(|_| AppError::request("cannot read JSON body"))?;
    let mut raw = Vec::new();
    loop {
        match stream.blocking_read(STREAM_CHUNK as u64) {
            Ok(chunk) if raw.len() + chunk.len() <= BODY_LIMIT => raw.extend_from_slice(&chunk),
            Ok(_) => return Err(AppError::new("body_too_large", "JSON body exceeds 16 KiB")),
            Err(StreamError::Closed) => break,
            Err(_) => return Err(AppError::request("cannot read JSON body")),
        }
    }
    drop(stream);
    drop(IncomingBody::finish(body));
    serde_json::from_slice(&raw).map_err(|_| AppError::request("invalid JSON body"))
}

fn write_body(body: OutgoingBody, raw: &[u8]) -> Result<(), AppError> {
    let error = || AppError::host("cannot write JSON body");
    let stream = body.write().map_err(|_| error())?;
    for chunk in raw.chunks(STREAM_CHUNK) {
        stream
            .blocking_write_and_flush(chunk)
            .map_err(|_| error())?;
    }
    drop(stream);
    OutgoingBody::finish(body, None).map_err(|_| error())
}

fn send_host(authority: &str, path: &str, value: &Value) -> Result<Value, AppError> {
    let table_view = value["operation"] == "view-table";
    let raw = serde_json::to_vec(value).map_err(|_| AppError::request("invalid JSON request"))?;
    if raw.len() > BODY_LIMIT {
        return Err(AppError::new("body_too_large", "JSON body exceeds 16 KiB"));
    }
    let error = || AppError::host("seat-local host request failed");
    let headers = json_fields();
    headers
        .set("content-length", &[raw.len().to_string().into_bytes()])
        .map_err(|_| error())?;
    let request = OutgoingRequest::new(headers);
    request.set_method(&Method::Post).map_err(|_| error())?;
    request
        .set_scheme(Some(&Scheme::Http))
        .map_err(|_| error())?;
    request
        .set_authority(Some(authority))
        .map_err(|_| error())?;
    request
        .set_path_with_query(Some(path))
        .map_err(|_| error())?;
    let body = request.body().map_err(|_| error())?;
    let future = outgoing_handler::handle(request, None).map_err(|_| error())?;
    write_body(body, &raw)?;
    let response = loop {
        if let Some(result) = future.get() {
            break result.map_err(|_| error())?.map_err(|_| error())?;
        }
        future.subscribe().block();
    };
    let status = response.status();
    let value = read_json(response.consume().map_err(|_| error())?)
        .map_err(|_| AppError::host("invalid seat-local host JSON response"))?;
    if status != 200 {
        if table_view {
            // Viewer responses expose public error codes and fixed messages.
            let (code, message) =
                match (status, value.pointer("/error/code").and_then(Value::as_str)) {
                    (403, Some(code @ "viewer_disabled")) => (code, "Room viewing is disabled"),
                    (404, Some(code @ "room_absent")) => {
                        (code, "No confirmed room matches the commitment")
                    }
                    (404, Some(code @ "table_not_ready")) => {
                        (code, "The public table is not ready")
                    }
                    _ => return Err(AppError::host("seat-local host rejected request")),
                };
            return Err(AppError {
                code: code.into(),
                message: message.into(),
                status,
            });
        }
        if let Some(code) = value.pointer("/error/code").and_then(Value::as_str)
            && let Some(message) = value.pointer("/error/message").and_then(Value::as_str)
            && matches!(
                (status, code),
                (400, "invalid_request" | "illegal_action")
                    | (404, "room_absent")
                    | (409, "stale_outpoint" | "wrong_contract" | "illegal_action")
            )
            && message.len() <= 512
        {
            return Err(AppError {
                code: code.into(),
                message: message.into(),
                status,
            });
        }
        return Err(AppError::host("seat-local host rejected request"));
    }
    Ok(value)
}

fn invoke(input: IncomingRequest) -> Result<Value, AppError> {
    if !matches!(input.method(), Method::Post)
        || !matches!(input.scheme(), None | Some(Scheme::Http))
    {
        return Err(AppError::request("expected a local HTTP POST"));
    }
    let authority = input
        .authority()
        .ok_or_else(|| AppError::request("missing HTTP authority"))?;
    let (ip, port) = authority
        .rsplit_once(':')
        .ok_or_else(|| AppError::request("missing local HTTP port"))?;
    if !ip.parse::<Ipv4Addr>().is_ok_and(|ip| ip.is_loopback())
        || !port
            .parse::<u16>()
            .is_ok_and(|port| (1..=32767).contains(&port))
    {
        return Err(AppError::request(
            "expected a literal loopback HTTP authority",
        ));
    }
    let path = input
        .path_with_query()
        .ok_or_else(|| AppError::request("missing HTTP path"))?;
    if !path.starts_with('/') || path.starts_with("//") || path.contains(['?', '#']) {
        return Err(AppError::request("expected a local HTTP route"));
    }
    let body = input
        .consume()
        .map_err(|_| AppError::request("missing JSON body"))?;
    let request = read_json(body)?;
    #[cfg(feature = "peer-observation")]
    if request["operation"] == "observe-local-peer" {
        let mut table = request;
        table["operation"] = json!("commit-table-v2");
        let summary = crate::poker::dispatch(table, |_| Err(AppError::host("no callback")))?;
        crate::observation::observe(
            summary["commitment"]
                .as_str()
                .ok_or_else(|| AppError::host("missing scope"))?,
            std::io::stdin().lock(),
            std::io::stdout().lock(),
        )?;
        return Ok(summary);
    }
    if request["operation"] == "web-asset" {
        return crate::assets::asset(&request);
    }
    let host = |value: &Value| send_host(&authority, &path, value);
    #[cfg(feature = "poker")]
    return crate::poker::dispatch(request, host);
    #[cfg(all(not(feature = "poker"), feature = "lobby"))]
    return crate::room::dispatch(request, host);
}

fn error_result(error: AppError) -> (u16, Value) {
    (
        error.status,
        json!({"error": {"code": error.code, "message": error.message}}),
    )
}

struct App;

impl wasip2::exports::http::incoming_handler::Guest for App {
    fn handle(input: IncomingRequest, output: ResponseOutparam) {
        let (mut status, value) = invoke(input).map_or_else(error_result, |value| (200, value));
        let mut raw = serde_json::to_vec(&value).expect("JSON value serializes");
        if raw.len() > BODY_LIMIT {
            status = 502;
            raw = br#"{"error":{"code":"host_failure","message":"response exceeds 16 KiB"}}"#
                .to_vec();
        }
        let response = OutgoingResponse::new(json_fields());
        response.set_status_code(status).expect("valid HTTP status");
        let body = response.body().expect("fresh HTTP response body");
        ResponseOutparam::set(output, Ok(response));
        let _ = write_body(body, &raw);
    }
}

wasip2::http::proxy::export!(App);
