use ark_ec::AffineRepr;
use ark_secp256k1::Affine;
use ark_serialize::{CanonicalDeserialize, CanonicalSerialize};
use k256::ecdsa::{Signature, VerifyingKey, signature::hazmat::PrehashVerifier};

use crate::{CARDS, Error, Hash, Identity, SignatureBytes};

pub(crate) type Ciphertext = (Affine, Affine);

pub(crate) fn encode<T: CanonicalSerialize>(value: &T) -> Vec<u8> {
    let mut encoded = Vec::with_capacity(value.compressed_size());
    value
        .serialize_compressed(&mut encoded)
        .expect("serializing to Vec is infallible");
    encoded
}

pub(crate) fn decode<T: CanonicalDeserialize + CanonicalSerialize>(
    bytes: &[u8],
    limit: usize,
) -> Result<T, Error> {
    if bytes.len() > limit {
        return Err(Error::Encoding);
    }
    let mut remaining = bytes;
    let value = T::deserialize_compressed(&mut remaining).map_err(|_| Error::Encoding)?;
    if !remaining.is_empty() || encode(&value) != bytes {
        return Err(Error::Encoding);
    }
    Ok(value)
}

pub(crate) fn check_point(bytes: &[u8]) -> Result<(), Error> {
    let point: Affine = decode(bytes, 33)?;
    if point.is_zero() {
        return Err(Error::Key);
    }
    Ok(())
}

pub(crate) fn encrypted_deck(bytes: &[u8]) -> Result<[Ciphertext; CARDS], Error> {
    let deck: [Ciphertext; CARDS] = decode(bytes, CARDS * 66)?;
    if deck
        .iter()
        .any(|(first, second)| first.is_zero() || second.is_zero())
    {
        return Err(Error::Card);
    }
    Ok(deck)
}

pub(crate) fn identity_key(encoded: &Identity) -> Result<VerifyingKey, Error> {
    let key = VerifyingKey::from_sec1_bytes(encoded).map_err(|_| Error::Terms)?;
    if key.to_encoded_point(true).as_bytes() != encoded {
        return Err(Error::Terms);
    }
    Ok(key)
}

pub(crate) fn verify_signature(
    identity: &VerifyingKey,
    message: &Hash,
    bytes: &SignatureBytes,
) -> Result<(), Error> {
    let signature = Signature::from_slice(bytes).map_err(|_| Error::IdentitySignature)?;
    if signature.normalize_s().is_some() {
        return Err(Error::IdentitySignature);
    }
    identity
        .verify_prehash(message, &signature)
        .map_err(|_| Error::IdentitySignature)
}
