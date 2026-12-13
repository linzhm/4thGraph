//! Off-chain provenance for the fixed-height YNS auction delivery.

mod bitcoin_stream;
mod direct_auction_source;
pub mod direct_namespace_fixed_delivery;
mod direct_namespace_source;

const MAX_MONEY: u64 = 2_100_000_000_000_000;

type Result<T> = std::result::Result<T, &'static str>;

fn field<const N: usize>(bytes: &[u8], offset: usize) -> [u8; N] {
    bytes[offset..offset + N].try_into().unwrap()
}
