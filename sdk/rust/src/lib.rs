//! Language bindings for the standard 4thGraph SDK contracts.

#[cfg(feature = "wallet-client")]
mod client;
#[cfg(feature = "wallet-client")]
pub use client::*;

#[cfg(feature = "project-contract")]
pub mod contract_abi;

#[cfg(feature = "foundry-client")]
pub mod foundry;
