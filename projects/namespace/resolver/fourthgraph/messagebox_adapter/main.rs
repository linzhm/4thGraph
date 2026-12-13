//! Single-identity stdio bridge for an operator-controlled loopback MessageBox.
use async_trait::async_trait;
use base64::{engine::general_purpose::STANDARD, Engine};
use message_box_client::{
    bsv::{
        auth::clients::auth_fetch::{AuthFetch, FetchOptions},
        primitives::{private_key::PrivateKey, public_key::PublicKey, utils::to_hex},
        wallet::{
            proto_wallet::ProtoWallet,
            types::{Counterparty, CounterpartyType, Protocol},
        },
    },
    transport::{Request, Response, Transport},
    AckRequest, Client, Error, ListRequest, Message, SendRequest, StoredMessage,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    env,
    fs::OpenOptions,
    io::{self, BufRead, Read, Write},
    net::SocketAddr,
    os::unix::fs::{OpenOptionsExt, PermissionsExt},
    path::Path,
    sync::Arc,
    time::Duration,
};
use tokio::sync::Mutex;

type Result<T> = std::result::Result<T, &'static str>;

const BOX: &str = "yns-archive-notices";
const MAX_BODY: usize = 8192;
const MAX_CIPHER: usize = MAX_BODY + 48; // SDK AES-GCM IV (32) and authentication tag (16).
const MAX_LINE: u64 = 2 * MAX_BODY as u64;
const PAGE_SIZE: u32 = 4;
const MAX_OFFSET: u32 = 100_000; // Pinned Rust server's default list offset limit.

struct LocalTransport {
    wallet: Arc<ProtoWallet>,
    auth: Mutex<AuthFetch<Arc<ProtoWallet>>>,
    expected_server: String,
}

#[async_trait]
impl Transport for LocalTransport {
    async fn execute(&self, request: Request) -> std::result::Result<Response, Error> {
        let mut auth = self.auth.lock().await;
        let headers = HashMap::from([("content-type".to_owned(), "application/json".to_owned())]);
        let response = tokio::time::timeout(
            Duration::from_secs(5),
            auth.fetch_with_options(
                request.url.as_str(),
                request.method,
                request.body,
                Some(headers),
                FetchOptions {
                    payment_retry_attempts: Some(1),
                },
            ),
        )
        .await;
        let response = match response {
            Err(_) => {
                *auth = AuthFetch::new(Arc::clone(&self.wallet));
                return Err(Error::Timeout);
            }
            Ok(Err(_)) => {
                *auth = AuthFetch::new(Arc::clone(&self.wallet));
                return Err(Error::Authentication(
                    "MessageBox authentication failed".into(),
                ));
            }
            Ok(Ok(response)) => response,
        };
        // AuthFetch authenticates the response; this additionally checks which
        // server signed it. AuthFetch discovers its peer before this check.
        if response.server_identity_key.as_deref() != Some(self.expected_server.as_str()) {
            *auth = AuthFetch::new(Arc::clone(&self.wallet));
            return Err(Error::Authentication(
                "unexpected MessageBox server identity".into(),
            ));
        }
        Ok(Response {
            status: response.status,
            body: response.body,
        })
    }
}

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "lowercase", deny_unknown_fields)]
enum Command {
    List { cursor: Option<String> },
    Send { recipient: String, body: String },
    Ack { mailbox_id: String },
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct StoredBody {
    message: String,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Envelope {
    encrypted_message: String,
}

fn public_key(value: &str) -> Result<PublicKey> {
    if value.len() != 66 || !value.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        return Err("invalid compressed public key");
    }
    let key = PublicKey::from_string(value).map_err(|_| "invalid compressed public key")?;
    if key.to_der_hex() != value {
        return Err("invalid compressed public key");
    }
    Ok(key)
}

fn key_file(path: &Path) -> Result<PrivateKey> {
    if !path.is_absolute() {
        return Err("identity file path must be absolute");
    }
    let file = OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)
        .map_err(|_| "cannot open private identity file")?;
    let metadata = file
        .metadata()
        .map_err(|_| "cannot inspect private identity file")?;
    if !metadata.is_file() || metadata.permissions().mode() & 0o077 != 0 {
        return Err("identity file must be private and regular");
    }
    let mut raw = String::new();
    file.take(67)
        .read_to_string(&mut raw)
        .map_err(|_| "cannot read private identity file")?;
    let key = raw.trim_end_matches(['\n', '\r']);
    if key.len() != 64 || raw.len() > 66 || !key.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        return Err("identity file must contain a 32-byte hex scalar");
    }
    let mut bytes = [0u8; 32];
    for (index, destination) in bytes.iter_mut().enumerate() {
        *destination = u8::from_str_radix(&key[2 * index..2 * index + 2], 16)
            .map_err(|_| "invalid private identity scalar")?;
    }
    PrivateKey::from_bytes(&bytes).map_err(|_| "invalid private identity scalar")
}

fn protocol(name: &str) -> Protocol {
    Protocol {
        security_level: 1,
        protocol: name.into(),
    }
}

fn peer(key: PublicKey) -> Counterparty {
    Counterparty {
        counterparty_type: CounterpartyType::Other,
        public_key: Some(key),
    }
}

fn decode_body(value: &str, bound: usize) -> Result<Vec<u8>> {
    if value.len() > bound.div_ceil(3) * 4 {
        return Err("invalid or oversized base64 body");
    }
    let decoded = STANDARD.decode(value).map_err(|_| "invalid base64 body")?;
    if decoded.is_empty() || decoded.len() > bound || STANDARD.encode(&decoded) != value {
        return Err("invalid or oversized base64 body");
    }
    Ok(decoded)
}

fn valid_id(id: &str) -> bool {
    !id.is_empty() && id.len() <= 256 && id.trim() == id && !id.chars().any(char::is_control)
}

fn rpc_failure(error: Error) -> &'static str {
    match error {
        Error::Timeout => "MessageBox request timed out",
        Error::Authentication(reason) if reason == "unexpected MessageBox server identity" => {
            "unexpected MessageBox server identity"
        }
        Error::Authentication(_) => "MessageBox authentication failed",
        _ => "MessageBox request failed",
    }
}

fn incoming(wallet: &ProtoWallet, message: StoredMessage) -> Option<Value> {
    if !valid_id(&message.message_id) || message.body.len() > 2 * MAX_CIPHER {
        return None;
    }
    let sender = public_key(&message.sender).ok()?;
    let body: StoredBody = serde_json::from_str(&message.body).ok()?;
    let envelope: Envelope = serde_json::from_str(&body.message).ok()?;
    let ciphertext = decode_body(&envelope.encrypted_message, MAX_CIPHER).ok()?;
    let plaintext = wallet
        .decrypt_sync(&ciphertext, &protocol("messagebox"), "1", &peer(sender))
        .ok()?;
    if plaintext.is_empty() || plaintext.len() > MAX_BODY {
        return None;
    }
    Some(json!({
        "sender": message.sender,
        "mailbox_id": message.message_id,
        "body": STANDARD.encode(plaintext),
        "encrypted_bytes": ciphertext.len()
    }))
}

async fn execute(
    client: &Client<LocalTransport>,
    wallet: &ProtoWallet,
    command: Command,
) -> Result<Value> {
    match command {
        Command::List { cursor } => {
            let offset = match cursor {
                None => 0,
                Some(cursor) => cursor
                    .parse::<u32>()
                    .ok()
                    .filter(|offset| *offset <= MAX_OFFSET && cursor == offset.to_string())
                    .ok_or("invalid mailbox cursor")?,
            };
            let page = client
                .list(&ListRequest {
                    message_box: BOX.into(),
                    limit: Some(PAGE_SIZE),
                    offset: Some(offset),
                    message_id: None,
                })
                .await
                .map_err(rpc_failure)?;
            let cursor = page.has_more.then(|| page.next_offset.to_string());
            let messages: Vec<_> = page
                .messages
                .into_iter()
                .filter_map(|item| incoming(wallet, item))
                .collect();
            Ok(json!({"status":"ok", "messages": messages, "cursor": cursor}))
        }
        Command::Send { recipient, body } => {
            let counterparty = peer(public_key(&recipient)?);
            let plaintext = decode_body(&body, MAX_BODY)?;
            // The server retains IDs until ACK. A private wallet HMAC prevents
            // another sender from reserving this delivery's ID.
            let mut data = recipient.as_bytes().to_vec(); // Fixed-width, canonical key.
            data.extend_from_slice(&plaintext);
            let id = wallet
                .create_hmac_sync(
                    &data,
                    &protocol("yns messagebox delivery"),
                    "1",
                    &Counterparty {
                        counterparty_type: CounterpartyType::Self_,
                        public_key: None,
                    },
                )
                .map_err(|_| "cannot derive MessageBox delivery ID")?;
            let mailbox_id = to_hex(&id);
            let ciphertext = wallet
                .encrypt_sync(&plaintext, &protocol("messagebox"), "1", &counterparty)
                .map_err(|_| "cannot encrypt MessageBox delivery")?;
            let result = client
                .send(&SendRequest {
                    message: Message {
                        recipient,
                        message_box: BOX.into(),
                        message_id: mailbox_id.clone(),
                        body: json!({"encryptedMessage": STANDARD.encode(&ciphertext)}).to_string(),
                    },
                })
                .await;
            let encrypted_bytes = match result {
                Ok(_) => Some(ciphertext.len()),
                Err(Error::Http {
                    status: 400,
                    error: Some(error),
                    ..
                }) if error.code == "ERR_DUPLICATE_MESSAGE" => None,
                Err(error) => return Err(rpc_failure(error)),
            };
            Ok(json!({"status":"ok", "mailbox_id": mailbox_id, "encrypted_bytes": encrypted_bytes}))
        }
        Command::Ack { mailbox_id } => {
            if !valid_id(&mailbox_id) {
                return Err("invalid mailbox ID");
            }
            client
                .acknowledge(&AckRequest {
                    message_ids: vec![mailbox_id],
                })
                .await
                .map_err(rpc_failure)?;
            Ok(json!({"status":"ok"}))
        }
    }
}

fn reply(output: &mut impl Write, response: Value) -> io::Result<()> {
    serde_json::to_writer(&mut *output, &response)?;
    output.write_all(b"\n")?;
    output.flush()
}

async fn run() -> Result<()> {
    let mut args = env::args_os().skip(1);
    let (Some(origin), Some(expected), Some(path), None) =
        (args.next(), args.next(), args.next(), args.next())
    else {
        return Err(
            "usage: yns-messagebox-adapter HTTP_LOOPBACK_ORIGIN SERVER_PUBKEY IDENTITY_FILE",
        );
    };
    let origin = origin.to_str().ok_or("invalid MessageBox origin")?;
    let endpoint: SocketAddr = origin
        .strip_prefix("http://")
        .and_then(|address| address.parse().ok())
        .ok_or("MessageBox requires a literal HTTP loopback socket")?;
    if !endpoint.ip().is_loopback() || endpoint.port() == 0 {
        return Err("MessageBox requires a literal HTTP loopback socket");
    }
    // The pinned SDK uses the default HTTP client. Keep that client away from
    // ambient proxies and provision this endpoint under the operator's control.
    for name in [
        "HTTP_PROXY",
        "http_proxy",
        "HTTPS_PROXY",
        "https_proxy",
        "ALL_PROXY",
        "all_proxy",
    ] {
        if env::var_os(name).is_some_and(|value| !value.is_empty()) {
            return Err(
                "MessageBox adapter requires a process without proxy environment variables",
            );
        }
    }
    let expected = public_key(expected.to_str().ok_or("invalid server identity")?)?.to_der_hex();
    let key = key_file(Path::new(&path))?;
    let identity = key.to_public_key().to_der_hex();
    if identity == expected {
        return Err("MessageBox server and operator identities must be distinct");
    }
    let wallet = Arc::new(ProtoWallet::new(key));
    let transport = LocalTransport {
        wallet: Arc::clone(&wallet),
        auth: Mutex::new(AuthFetch::new(Arc::clone(&wallet))),
        expected_server: expected,
    };
    let client = Client::new(origin, transport).map_err(|_| "invalid MessageBox origin")?;
    let mut output = io::stdout().lock();
    reply(&mut output, json!({"status":"ready", "identity":identity}))
        .map_err(|_| "cannot write reply")?;
    let mut input = io::stdin().lock();
    loop {
        let mut line = Vec::new();
        if (&mut input)
            .take(MAX_LINE)
            .read_until(b'\n', &mut line)
            .map_err(|_| "cannot read command")?
            == 0
        {
            return Ok(());
        }
        if line.last() != Some(&b'\n') {
            reply(
                &mut output,
                json!({"status":"error", "reason":"incomplete or oversized command"}),
            )
            .map_err(|_| "cannot write reply")?;
            return Err("command frame exceeded its boundary");
        }
        let response = match serde_json::from_slice(&line) {
            Ok(command) => execute(&client, &wallet, command).await,
            Err(_) => Err("invalid command"),
        };
        let response = response.unwrap_or_else(|reason| json!({"status":"error", "reason":reason}));
        reply(&mut output, response).map_err(|_| "cannot write reply")?;
    }
}

#[tokio::main]
async fn main() -> Result<()> {
    run().await
}
