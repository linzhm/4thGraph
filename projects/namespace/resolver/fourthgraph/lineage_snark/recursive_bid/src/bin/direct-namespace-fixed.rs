//! Produce and verify source receipts for public fixed-height delivery.

mod profile {
    pub use yns_recursive_bid::direct_namespace_fixed_delivery::*;

    pub fn image(state: &State) -> [u8; 32] {
        state.image()
    }
}

#[path = "support/direct_source_host.rs"]
mod host;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    host::main()
}
