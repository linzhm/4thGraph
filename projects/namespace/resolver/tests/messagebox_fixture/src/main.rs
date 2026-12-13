//! Test-only process bridge to the pinned MessageBox client and server.
use base64::{engine::general_purpose::STANDARD, Engine};
use message_box_client::{
    bsv::{
        primitives::{
            private_key::PrivateKey, public_key::PublicKey, random::random_bytes, utils::to_hex,
        },
        wallet::{
            interfaces::{DecryptArgs, EncryptArgs, WalletInterface},
            proto_wallet::ProtoWallet,
            types::{Counterparty, CounterpartyType, Protocol},
        },
    },
    transport::AuthTransport,
    AckRequest, Client, ListRequest, Message, SendRequest,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    fs,
    io::{self, BufRead, BufReader, Read, Write},
    net::SocketAddr,
    os::unix::fs::OpenOptionsExt,
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::mpsc,
    thread,
    time::{Duration, Instant},
};

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;

const BOX: &str = "yns-archive-notices";
const MAX_BODY: usize = 8192;
const MAX_LINE: u64 = 2 * MAX_BODY as u64;

struct Server {
    binary: PathBuf,
    directory: PathBuf,
    identity: String,
    address: SocketAddr,
    child: Option<Child>,
}

impl Server {
    fn new(binary: PathBuf, root: &Path) -> Result<Self> {
        if !binary.is_absolute() || !root.is_absolute() {
            return Err(
                "expected absolute paths to the isolated server and fixture directory".into(),
            );
        }
        let directory = root.join("messagebox");
        fs::create_dir(&directory)?;
        let key = PrivateKey::from_random()?;
        fs::OpenOptions::new()
            .create_new(true)
            .write(true)
            .mode(0o600)
            .open(directory.join("identity.key"))?
            .write_all(key.to_hex().as_bytes())?;
        Ok(Self {
            binary,
            directory,
            identity: key.to_public_key().to_der_hex(),
            address: "127.0.0.1:0".parse()?,
            child: None,
        })
    }

    fn start(&mut self) -> Result<()> {
        if self.child.is_some() {
            return Err("MessageBox is already running".into());
        }
        let config = self.directory.join("config.json");
        fs::write(
            &config,
            serde_json::to_vec(&json!({
                "bind": self.address.to_string(),
                "dataDir": self.directory.join("data"),
                "identityKeyFile": self.directory.join("identity.key"),
                "freeBoxes": [BOX],
                "corsMode": "disabled",
                "enableWebSockets": false
            }))?,
        )?;
        let mut child = Command::new(&self.binary)
            .arg(config)
            .env_clear()
            .env("ENABLE_FIREBASE", "false")
            .stdout(Stdio::piped())
            .spawn()?;
        let output = child.stdout.take().expect("piped MessageBox stdout");
        self.child = Some(child);
        let (ready_tx, ready_rx) = mpsc::sync_channel(1);
        thread::spawn(move || {
            let mut stdout = BufReader::new(output);
            let mut line = String::new();
            let result = (&mut stdout).take(4096).read_line(&mut line).map(|_| line);
            let _ = ready_tx.send(result);
            let _ = io::copy(&mut stdout, &mut io::sink());
        });
        let line = ready_rx.recv_timeout(Duration::from_secs(15))??;
        let ready: Value = serde_json::from_str(&line)?;
        let address: SocketAddr = ready["address"]
            .as_str()
            .ok_or("missing listener address")?
            .parse()?;
        if ready["status"] != "ready"
            || ready["identityKey"] != self.identity
            || !address.ip().is_loopback()
            || (self.address.port() != 0 && address != self.address)
        {
            return Err("MessageBox did not activate the expected isolated listener".into());
        }
        self.address = address;
        Ok(())
    }

    fn stop(&mut self) -> Result<()> {
        let child = self.child.as_mut().ok_or("MessageBox is not running")?;
        if !Command::new("/bin/kill")
            .args(["-INT", &child.id().to_string()])
            .status()?
            .success()
        {
            return Err("failed to signal the owned MessageBox process".into());
        }
        let deadline = Instant::now() + Duration::from_secs(10);
        loop {
            if let Some(status) = child.try_wait()? {
                self.child = None;
                if !status.success() {
                    return Err(format!("MessageBox exited with {status}").into());
                }
                return Ok(());
            }
            if Instant::now() >= deadline {
                return Err("MessageBox did not shut down before the deadline".into());
            }
            thread::sleep(Duration::from_millis(25));
        }
    }

    fn origin(&self) -> String {
        format!("http://{}", self.address)
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        if let Some(child) = &mut self.child {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "lowercase")]
enum Actor {
    Source,
    Mirror,
    Other,
}

impl Actor {
    fn index(self) -> usize {
        match self {
            Self::Source => 0,
            Self::Mirror => 1,
            Self::Other => 2,
        }
    }
}

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "lowercase", deny_unknown_fields)]
enum Operation {
    Send {
        from: Actor,
        to: Actor,
        body: String,
    },
    Receive {
        recipient: Actor,
    },
    Ack {
        recipient: Actor,
        mailbox_id: String,
    },
    Restart,
    Exit,
}

fn client(server: &Server, key: &PrivateKey) -> Result<Client<AuthTransport>> {
    let transport =
        AuthTransport::new(ProtoWallet::new(key.clone())).with_timeout(Duration::from_secs(5));
    Ok(Client::new(&server.origin(), transport)?.with_response_limit(128 * 1024))
}

fn protocol() -> Protocol {
    Protocol {
        security_level: 1,
        protocol: "messagebox".into(),
    }
}

fn peer(key: PublicKey) -> Counterparty {
    Counterparty {
        counterparty_type: CounterpartyType::Other,
        public_key: Some(key),
    }
}

async fn send(
    server: &Server,
    sender: &PrivateKey,
    recipient: &PrivateKey,
    body: &str,
) -> Result<Value> {
    let plaintext = STANDARD.decode(body)?;
    let size = plaintext.len();
    if size == 0 || size > MAX_BODY {
        return Err("expected bounded nonempty notice bytes".into());
    }
    let public = recipient.to_public_key();
    let ciphertext = ProtoWallet::new(sender.clone())
        .encrypt(
            EncryptArgs {
                protocol_id: protocol(),
                key_id: "1".into(),
                counterparty: peer(public.clone()),
                plaintext,
                privileged: false,
                privileged_reason: None,
                seek_permission: None,
            },
            None,
        )
        .await?
        .ciphertext;
    let mailbox_id = to_hex(&random_bytes(32));
    let address = public.to_der_hex();
    let opaque = json!({"encryptedMessage": STANDARD.encode(&ciphertext)}).to_string();
    let reply = client(server, sender)?
        .send(&SendRequest {
            message: Message {
                recipient: address.clone(),
                message_box: BOX.into(),
                message_id: mailbox_id.clone(),
                body: opaque,
            },
        })
        .await?;
    if reply.results.len() != 1
        || reply.results[0].message_id != mailbox_id
        || reply.results[0].recipient != address
    {
        return Err("MessageBox did not confirm the exact delivery".into());
    }
    Ok(
        json!({"status": "ok", "mailbox_id": mailbox_id, "plaintext_bytes": size, "encrypted_bytes": ciphertext.len()}),
    )
}

async fn receive(server: &Server, key: &PrivateKey) -> Result<Value> {
    let page = client(server, key)?
        .list(&ListRequest {
            message_box: BOX.into(),
            limit: Some(5),
            ..Default::default()
        })
        .await?;
    let wallet = ProtoWallet::new(key.clone());
    let mut messages = Vec::with_capacity(page.messages.len());
    for message in page.messages {
        let wire: Value = serde_json::from_str(&message.body)?;
        let envelope: Value =
            serde_json::from_str(wire["message"].as_str().ok_or("missing MessageBox body")?)?;
        let ciphertext = STANDARD.decode(
            envelope["encryptedMessage"]
                .as_str()
                .ok_or("missing encrypted notice")?,
        )?;
        let encrypted_bytes = ciphertext.len();
        let plaintext = wallet
            .decrypt(
                DecryptArgs {
                    protocol_id: protocol(),
                    key_id: "1".into(),
                    counterparty: peer(PublicKey::from_string(&message.sender)?),
                    ciphertext,
                    privileged: false,
                    privileged_reason: None,
                    seek_permission: None,
                },
                None,
            )
            .await?
            .plaintext;
        if plaintext.is_empty() || plaintext.len() > MAX_BODY {
            return Err("received notice outside the test byte limit".into());
        }
        messages.push(json!({"sender": message.sender, "mailbox_id": message.message_id,
                             "body": STANDARD.encode(plaintext), "encrypted_bytes": encrypted_bytes}));
    }
    Ok(json!({"status": "ok", "messages": messages, "has_more": page.has_more}))
}

fn reply(output: &mut impl Write, response: &Value) -> Result<()> {
    serde_json::to_writer(&mut *output, response)?;
    output.write_all(b"\n")?;
    output.flush()?;
    Ok(())
}

#[tokio::main]
async fn main() -> Result<()> {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    if args.len() != 2 {
        return Err(
            "expected MESSAGEBOX_SERVER and the private temporary fixture directory".into(),
        );
    }
    let mut server = Server::new(PathBuf::from(&args[0]), Path::new(&args[1]))?;
    server.start()?;
    let keys = [
        PrivateKey::from_random()?,
        PrivateKey::from_random()?,
        PrivateKey::from_random()?,
    ];
    let identity = |actor: Actor| keys[actor.index()].to_public_key().to_der_hex();
    let mut output = io::stdout().lock();
    reply(
        &mut output,
        &json!({
            "status": "ready", "origin": server.origin(), "server_identity": server.identity,
            "identities": {"source": identity(Actor::Source), "mirror": identity(Actor::Mirror), "other": identity(Actor::Other)}
        }),
    )?;

    let mut input = io::stdin().lock();
    loop {
        let mut line = Vec::new();
        if (&mut input).take(MAX_LINE).read_until(b'\n', &mut line)? == 0 {
            break;
        }
        if line.last() != Some(&b'\n') {
            return Err("incomplete or oversized fixture request".into());
        }
        let operation: Operation = serde_json::from_slice(&line)?;
        let result = match operation {
            Operation::Send { from, to, body } => {
                send(&server, &keys[from.index()], &keys[to.index()], &body).await
            }
            Operation::Receive { recipient } => receive(&server, &keys[recipient.index()]).await,
            Operation::Ack {
                recipient,
                mailbox_id,
            } => client(&server, &keys[recipient.index()])?
                .acknowledge(&AckRequest {
                    message_ids: vec![mailbox_id],
                })
                .await
                .map(|_| json!({"status": "ok"}))
                .map_err(Into::into),
            Operation::Restart => {
                server.stop()?;
                server.start()?;
                Ok(
                    json!({"status": "ok", "origin": server.origin(), "server_identity": server.identity}),
                )
            }
            Operation::Exit => break,
        };
        match result {
            Ok(value) => reply(&mut output, &value)?,
            Err(error) => reply(
                &mut output,
                &json!({"status": "error", "reason": error.to_string()}),
            )?,
        }
    }
    server.stop()?;
    reply(&mut output, &json!({"status": "stopped"}))
}
