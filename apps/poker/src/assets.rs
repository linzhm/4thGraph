//! Only compiled guest assets are visible. The name never selects a host file.
use crate::AppError;
use serde_json::{Value, json};

pub fn asset(request: &Value) -> Result<Value, AppError> {
    #[cfg(feature = "lobby")]
    let page = include_str!("../web/lobby.js");
    #[cfg(feature = "poker")]
    let page = include_str!("../web/poker.js");
    let asset = match request["name"].as_str() {
        Some("index.html") => include_str!("../web/index.html"),
        Some("common.js") => include_str!("../web/common.js"),
        Some("style.css") => include_str!("../web/style.css"),
        Some("app.js") => page,
        _ => return Err(AppError::request("unknown page asset")),
    };
    Ok(json!({"asset":asset}))
}
