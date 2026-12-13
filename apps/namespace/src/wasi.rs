use wasip2::http::types::*;
use wasip2::io::streams::StreamError;

struct App;

fn read(input: IncomingRequest) -> Option<Vec<u8>> {
    if !matches!(input.method(), Method::Post) {
        return None;
    }
    let body = input.consume().ok()?;
    let stream = body.stream().ok()?;
    let mut raw = Vec::new();
    loop {
        match stream.blocking_read(4096) {
            Ok(chunk) if raw.len() + chunk.len() <= super::LIMIT => raw.extend(chunk),
            Err(StreamError::Closed) => break,
            _ => return None,
        }
    }
    drop(stream);
    drop(IncomingBody::finish(body));
    Some(raw)
}

impl wasip2::exports::http::incoming_handler::Guest for App {
    fn handle(input: IncomingRequest, output: ResponseOutparam) {
        let (status, raw) = super::request(&read(input).unwrap_or_default());
        let headers =
            Fields::from_list(&[("content-type".into(), b"application/json".to_vec())]).unwrap();
        let response = OutgoingResponse::new(headers);
        response.set_status_code(status).unwrap();
        let body = response.body().unwrap();
        ResponseOutparam::set(output, Ok(response));
        let Ok(stream) = body.write() else { return };
        for chunk in raw.chunks(4096) {
            if stream.blocking_write_and_flush(chunk).is_err() {
                return;
            }
        }
        drop(stream);
        let _ = OutgoingBody::finish(body, None);
    }
}
wasip2::http::proxy::export!(App);
