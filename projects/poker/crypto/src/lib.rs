//! Experimental six-seat n-of-n private dealing and reveal verification.

// ziffle 0.1.0 hashes encoded usize values in its transcript.
#[cfg(not(target_pointer_width = "64"))]
compile_error!("poker-privacy-v1 supports only 64-bit ziffle transcripts");

mod deal;
mod setup;
mod wire;

use sha2::{Digest, Sha256};

pub use deal::{
    ActivationBinding, ActivationView, BoardShares, ExitBundle, HoleShare, Phase, PreparedHand,
    ProtectedState, Share, Street,
};
pub use setup::{HandTerms, LocalKey, Registration, ShuffleStep, Transcript, make_key};

pub const PROFILE: &str = "poker-ziffle-secp256k1-six-v1";
pub const SEATS: usize = 6;
pub const CARDS: usize = 52;
pub type Hash = [u8; 32];
pub type Identity = [u8; 33];
pub type SignatureBytes = [u8; 64];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Error {
    Terms,
    Seat,
    IdentitySignature,
    Encoding,
    Key,
    KeyProof,
    ShuffleOrder,
    ShuffleProof,
    IncompleteShuffle,
    Activation,
    Release,
    ShareProof,
    ShareSet,
    Card,
}

impl core::fmt::Display for Error {
    fn fmt(&self, formatter: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        write!(formatter, "{self:?}")
    }
}

impl std::error::Error for Error {}

fn digest(domain: &[u8], fields: &[&[u8]]) -> Hash {
    let mut hash = Sha256::new();
    field(&mut hash, PROFILE.as_bytes());
    field(&mut hash, domain);
    for value in fields {
        field(&mut hash, value);
    }
    hash.finalize().into()
}

fn field(hash: &mut Sha256, value: &[u8]) {
    hash.update((value.len() as u64).to_be_bytes());
    hash.update(value);
}
