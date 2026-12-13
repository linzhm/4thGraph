use crate::smt::{hash, Digest};
use k256::ecdsa::{signature::hazmat::PrehashVerifier, Signature as EcdsaSignature, VerifyingKey};
use serde::{Deserialize, Serialize};

pub type Result<T> = std::result::Result<T, String>;
pub const MAX_MONEY: u64 = 2_100_000_000_000_000;

#[derive(Clone, Copy, Debug, Eq, Ord, PartialEq, PartialOrd, Serialize, Deserialize)]
#[serde(try_from = "String", into = "String")]
pub struct Id(pub Digest);

impl TryFrom<String> for Id {
    type Error = String;

    fn try_from(value: String) -> Result<Self> {
        let mut bytes = [0; 32];
        hex::decode_to_slice(&value, &mut bytes).map_err(|_| "invalid 32-byte digest")?;
        if hex::encode(bytes) != value {
            return Err("digest must use lowercase hexadecimal".into());
        }
        Ok(Self(bytes))
    }
}

impl From<Id> for String {
    fn from(value: Id) -> Self {
        hex::encode(value.0)
    }
}

pub fn commit<T: Serialize>(domain: &str, object: &T) -> Id {
    let mut encoded = domain.as_bytes().to_vec();
    encoded.push(0);
    encoded.extend(serde_json::to_vec(object).expect("protocol types serialize"));
    Id(hash(&encoded))
}

pub fn public_key(key: &str) -> Result<VerifyingKey> {
    let bytes = hex::decode(key).map_err(|_| "invalid public key encoding")?;
    if bytes.len() != 33 || hex::encode(&bytes) != key {
        return Err("expected a canonical compressed secp256k1 public key".into());
    }
    VerifyingKey::from_sec1_bytes(&bytes).map_err(|_| "invalid secp256k1 public key".into())
}

pub(crate) fn verify_authorization(key: &str, encoded: &str, digest: Id) -> Result<()> {
    let bytes = hex::decode(encoded).map_err(|_| "invalid signature encoding")?;
    if hex::encode(&bytes) != encoded {
        return Err("signature must use lowercase hexadecimal".into());
    }
    let signature = EcdsaSignature::from_slice(&bytes).map_err(|_| "invalid compact signature")?;
    if signature.normalize_s().is_some() {
        return Err("signature is not low-S".into());
    }
    public_key(key)?
        .verify_prehash(&digest.0, &signature)
        .map_err(|_| "invalid authorization signature".into())
}

pub fn is_label(label: &str) -> bool {
    let valid_end = |byte: u8| byte.is_ascii_lowercase() || byte.is_ascii_digit();
    let bytes = label.as_bytes();
    !bytes.is_empty()
        && bytes.len() <= 63
        && valid_end(bytes[0])
        && valid_end(bytes[bytes.len() - 1])
        && bytes.iter().all(|&byte| valid_end(byte) || byte == b'-')
}

#[derive(Clone, Copy, Debug, Eq, Ord, PartialEq, PartialOrd, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Outpoint {
    pub txid: Id,
    pub vout: u32,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
pub enum Output {
    Coin {
        owner: String,
        satoshis: u64,
    },
    Free {
        label: String,
        satoshis: u64,
    },
    Lease {
        label: String,
        generation: u64,
        owner: String,
        expiry: u32,
        zone: Id,
        satoshis: u64,
    },
}

impl Output {
    pub fn amount(&self) -> u64 {
        match self {
            Self::Coin { satoshis, .. }
            | Self::Free { satoshis, .. }
            | Self::Lease { satoshis, .. } => *satoshis,
        }
    }

    pub fn label(&self) -> Option<&str> {
        match self {
            Self::Coin { .. } => None,
            Self::Free { label, .. } | Self::Lease { label, .. } => Some(label),
        }
    }
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Entry {
    pub outpoint: Outpoint,
    pub output: Output,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Price {
    pub delay: u32,
    pub satoshis: u64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Policy {
    pub network: String,
    pub anchor: Id,
    pub anchor_height: u32,
    pub opens: u32,
    pub term: u32,
    pub renewal_window: u32,
    pub reclaim_delay: u32,
    pub recipient: String,
    pub prices: Vec<Price>,
    pub initial: Vec<Entry>,
}

impl Policy {
    pub fn root(&self) -> Id {
        commit("yns/reference/v1/namespace", self)
    }

    pub fn renewal_fee(&self) -> u64 {
        self.prices.last().expect("validated price table").satoshis
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
pub enum Operation {
    Claim { tier: u32, start: u32 },
    Renew,
    Update,
    Transfer { price: u64 },
    SpendCoins,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Body {
    pub operation: Operation,
    pub inputs: Vec<Outpoint>,
    pub outputs: Vec<Output>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Signature {
    pub key: String,
    pub signature: String,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Transaction {
    pub body: Body,
    pub signatures: Vec<Signature>,
}

impl Transaction {
    pub fn signing_digest(root: Id, body: &Body) -> Id {
        commit("yns/reference/v1/signature", &(root, body))
    }

    pub fn id(&self, root: Id) -> Id {
        commit("yns/reference/v1/transaction", &(root, self))
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Block {
    pub previous: Id,
    pub height: u32,
    pub transactions: Vec<Transaction>,
}

impl Block {
    pub fn id(&self, root: Id) -> Id {
        commit("yns/reference/v1/block", &(root, self))
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Checkpoint {
    pub namespace: Id,
    pub block: Id,
    pub height: u32,
    pub state_root: Id,
}
