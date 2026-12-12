//! One private observation for the local owner. No seat or payment authority.
use crate::AppError;
use sha2::{Digest, Sha256};
use std::io::{Read, Write};

pub(crate) fn observe(
    scope: &str,
    input: impl Read,
    mut output: impl Write,
) -> Result<(), AppError> {
    if !crate::lowercase_hash(scope) || scope.bytes().all(|b| b == b'0') {
        return Err(AppError::request("invalid comparison scope"));
    }
    let scope: [u8; 32] =
        std::array::from_fn(|i| u8::from_str_radix(&scope[i * 2..i * 2 + 2], 16).unwrap());
    let unavailable = || AppError::host("private observation unavailable");
    let mut endpoint = Vec::new();
    input
        .take(34)
        .read_to_end(&mut endpoint)
        .map_err(|_| unavailable())?;
    if endpoint.len() != 33 || k256::PublicKey::from_sec1_bytes(&endpoint).is_err() {
        return Err(unavailable());
    }
    // MOSAIC ColdRoute::scoped_diagnostics, endpoint label only.
    let label = Sha256::new()
        .chain_update(b"Mosaic/route-snapshot/v1\0")
        .chain_update(scope)
        .chain_update(b"endpoint\0")
        .chain_update(endpoint)
        .finalize();
    output
        .write_all(&label)
        .and_then(|_| output.flush())
        .map_err(|_| unavailable())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn exact_endpoint_and_scope_only() {
        let mut key = vec![2];
        key.extend([
            0x79, 0xbe, 0x66, 0x7e, 0xf9, 0xdc, 0xbb, 0xac, 0x55, 0xa0, 0x62, 0x95, 0xce, 0x87,
            0x0b, 0x07, 0x02, 0x9b, 0xfc, 0xdb, 0x2d, 0xce, 0x28, 0xd9, 0x59, 0xf2, 0x81, 0x5b,
            0x16, 0xf8, 0x17, 0x98,
        ]);
        let scope = "11".repeat(32);
        let mut first = Vec::new();
        observe(&scope, &key[..], &mut first).unwrap();
        assert_eq!(
            first,
            [
                67, 112, 81, 211, 91, 73, 187, 179, 175, 178, 6, 199, 185, 202, 65, 204, 22, 201,
                58, 99, 170, 251, 10, 56, 227, 107, 63, 160, 212, 220, 83, 67
            ]
        );
        let mut other = Vec::new();
        observe(&"22".repeat(32), &key[..], &mut other).unwrap();
        assert_ne!(first, other);
        let mut rejected = Vec::new();
        assert!(observe(&"00".repeat(32), &key[..], &mut rejected).is_err());
        assert!(observe(&scope, &key[..32], &mut rejected).is_err());
        assert!(observe(&scope, &[0u8; 33][..], &mut rejected).is_err());
        key.push(0);
        assert!(observe(&scope, &key[..], &mut rejected).is_err());
        assert!(rejected.is_empty());
    }
}
