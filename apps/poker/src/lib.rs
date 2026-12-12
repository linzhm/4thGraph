//! Local Poker and Poker Lobby guests for the MOSAIC WASI HTTP host.

#[cfg(feature = "peer-observation")]
mod observation;

#[cfg(target_arch = "wasm32")]
mod assets;
#[cfg(feature = "poker")]
mod poker;
#[cfg(feature = "lobby")]
mod room;
mod terms;
#[cfg(target_arch = "wasm32")]
mod wasi;

#[derive(Debug)]
pub(crate) struct AppError {
    pub(crate) code: String,
    pub(crate) message: String,
    status: u16,
}

impl AppError {
    pub(crate) fn new(code: &str, message: &str) -> Self {
        let status = match code {
            "host_failure" | "host_mismatch" => 502,
            "body_too_large" => 413,
            _ => 400,
        };
        Self {
            code: code.into(),
            message: message.into(),
            status,
        }
    }

    pub(crate) fn request(message: &str) -> Self {
        Self::new("invalid_request", message)
    }

    pub(crate) fn host(message: &str) -> Self {
        Self::new("host_failure", message)
    }
}

#[cfg(feature = "poker")]
pub(crate) fn lowercase_hash(value: &str) -> bool {
    value.len() == 64
        && value
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

#[cfg(all(target_arch = "wasm32", not(any(feature = "poker", feature = "lobby"))))]
compile_error!("select the poker or lobby app for a WASI build");
#[cfg(all(target_arch = "wasm32", feature = "poker", feature = "lobby"))]
compile_error!("build the poker and lobby apps as separate WASI components");
