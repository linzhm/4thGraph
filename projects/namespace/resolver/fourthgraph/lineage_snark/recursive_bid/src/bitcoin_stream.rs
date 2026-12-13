//! Byte-exact streaming primitives for native transaction proofs.

use std::io::{self, Read, Take};

use risc0_zkvm::sha::rust_crypto::Sha256 as AcceleratedSha256;
use sha2::{Digest, Sha256};

use crate::Result;

// The pinned RISC Zero wrapper computes the trailer bit length in a u32.
const ACCELERATED_MAX_BYTES: u64 = u32::MAX as u64 / 8;

pub(crate) fn array<const N: usize>(input: &mut impl Read) -> Result<[u8; N]> {
    let mut bytes = [0; N];
    input
        .read_exact(&mut bytes)
        .map_err(|_| "could not read exact Bitcoin wire bytes")?;
    Ok(bytes)
}

pub(crate) fn compact_size(input: &mut impl Read) -> Result<u64> {
    let (value, minimum) = match array::<1>(input)?[0] {
        short @ 0..=252 => return Ok(u64::from(short)),
        253 => (u64::from(u16::from_le_bytes(array(input)?)), 253),
        254 => (u64::from(u32::from_le_bytes(array(input)?)), 65_536),
        255 => (u64::from_le_bytes(array(input)?), 4_294_967_296),
    };
    if value < minimum {
        return Err("noncanonical CompactSize in Bitcoin wire data");
    }
    Ok(value)
}

pub(crate) fn skip(input: &mut impl Read, mut remaining: u64) -> Result<()> {
    let mut scratch = [0; 8 * 1024];
    while remaining != 0 {
        let size = remaining.min(scratch.len() as u64) as usize;
        input
            .read_exact(&mut scratch[..size])
            .map_err(|_| "could not read exact Bitcoin wire bytes")?;
        remaining -= size as u64;
    }
    Ok(())
}

/// Hash every consumed byte, including bytes a caller skips while parsing.
pub(crate) struct HashingRead<R> {
    reader: R,
    sha: WireSha256,
}

enum WireSha256 {
    FullLength(Sha256),
    Accelerated(AcceleratedSha256),
}

impl<R: Read> HashingRead<R> {
    pub(crate) fn new(reader: R) -> Self {
        Self {
            reader,
            sha: WireSha256::FullLength(Sha256::new()),
        }
    }

    /// Finish SHA256d in wire order without consuming any further bytes.
    pub(crate) fn txid(self) -> [u8; 32] {
        match self.sha {
            WireSha256::FullLength(sha) => Sha256::digest(sha.finalize()).into(),
            WireSha256::Accelerated(sha) => AcceleratedSha256::digest(sha.finalize()).into(),
        }
    }
}

impl<'a, R: Read> HashingRead<&'a mut Take<R>> {
    /// The read frame enforces the largest possible message before hashing.
    pub(crate) fn from_frame(reader: &'a mut Take<R>) -> Self {
        if reader.limit() > ACCELERATED_MAX_BYTES {
            return Self::new(reader);
        }
        Self {
            reader,
            sha: WireSha256::Accelerated(AcceleratedSha256::new()),
        }
    }
}

impl<R: Read> Read for HashingRead<R> {
    fn read(&mut self, bytes: &mut [u8]) -> io::Result<usize> {
        let count = self.reader.read(bytes)?;
        match &mut self.sha {
            WireSha256::FullLength(sha) => sha.update(&bytes[..count]),
            WireSha256::Accelerated(sha) => sha.update(&bytes[..count]),
        }
        Ok(count)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Chunked<'a> {
        data: &'a [u8],
        limit: usize,
    }

    impl Read for Chunked<'_> {
        fn read(&mut self, bytes: &mut [u8]) -> io::Result<usize> {
            let limit = self.limit.min(bytes.len());
            self.data.read(&mut bytes[..limit])
        }
    }

    #[test]
    fn compact_size_checks_all_widths_and_short_reads() {
        for (wire, value) in [
            (&[252][..], 252),
            (&[253, 253, 0], 253),
            (&[253, 255, 255], 65_535),
            (&[254, 0, 0, 1, 0], 65_536),
            (&[255, 0, 0, 0, 0, 1, 0, 0, 0], 4_294_967_296),
        ] {
            let mut input = Chunked {
                data: wire,
                limit: 1,
            };
            assert_eq!(compact_size(&mut input), Ok(value));
            assert!(input.data.is_empty());
        }
        for wire in [
            &[253, 252, 0][..],
            &[254, 255, 255, 0, 0],
            &[255, 255, 255, 255, 255, 0, 0, 0, 0],
            &[254, 0, 0, 1],
        ] {
            assert!(compact_size(&mut &wire[..]).is_err());
        }
    }

    #[test]
    fn streamed_sha256d_matches_the_full_bytes_and_stops_at_the_end() {
        for data_len in [0usize, 55, 56, 63, 64, 65, 16_385, 65_537, 128_123] {
            let mut envelope = (0..data_len)
                .map(|index| (index % 251) as u8)
                .collect::<Vec<_>>();
            envelope.push(0xb7);
            let expected: [u8; 32] = Sha256::digest(Sha256::digest(&envelope[..data_len])).into();
            for limit in [1, 17, 64, 117, 8_192] {
                let mut input = Chunked {
                    data: &envelope,
                    limit,
                };
                let mut hashing = HashingRead::new(&mut input);
                skip(&mut hashing, data_len as u64).unwrap();
                assert_eq!(hashing.txid(), expected);
                assert_eq!(input.data, &[0xb7]);

                let mut frame = Chunked { data: &envelope, limit }.take(data_len as u64);
                let mut hashing = HashingRead::from_frame(&mut frame);
                skip(&mut hashing, data_len as u64).unwrap();
                assert_eq!(hashing.txid(), expected);
                assert_eq!(frame.into_inner().data, &[0xb7]);
            }
        }
        assert!(skip(&mut &b"short"[..], 6).is_err());
    }

    #[test]
    fn acceleration_requires_a_frame_within_the_supported_bit_length() {
        let mut supported = io::empty().take(ACCELERATED_MAX_BYTES);
        let mut larger = io::empty().take(ACCELERATED_MAX_BYTES + 1);
        assert!(matches!(HashingRead::from_frame(&mut supported).sha, WireSha256::Accelerated(_)));
        assert!(matches!(HashingRead::from_frame(&mut larger).sha, WireSha256::FullLength(_)));
    }
}
