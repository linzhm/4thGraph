//! Export a test oracle from a typed, authenticated V8 receipt, never a lock witness.
use bincode::Options;
use risc0_zkvm::{InnerReceipt, Receipt};
use std::{env, fs, path::PathBuf};

#[test]
#[ignore = "requires the two-BID succinct receipt and its signed graph frontier"]
fn authenticated_globals() {
    let dir = PathBuf::from(env::var_os("YNS_HISTORY").unwrap());
    let read = |name: &str| fs::read(dir.join(name)).unwrap();
    let journal = read("frontier");
    assert_eq!(journal.len(), 584);
    assert_eq!(journal, read("proved-bids/confirmation.journal"));
    let image: [u8; 32] = journal[8..40].try_into().unwrap();
    assert_eq!(image.as_slice(), read("proved-bids/image-id.bin"));
    let options = bincode::DefaultOptions::new()
        .with_fixint_encoding()
        .reject_trailing_bytes()
        .with_limit(1 << 20);
    assert!(options.deserialize::<Receipt>(&[]).is_err());
    let mut receipt: Receipt = options
        .deserialize(&read("proved-bids/confirmation.receipt"))
        .unwrap();
    assert_eq!(receipt.journal.bytes, journal);
    receipt.verify(image).unwrap();
    let InnerReceipt::Succinct(inner) = &mut receipt.inner else {
        panic!("expected a succinct recursion seal");
    };
    let globals: Vec<u8> = inner.seal[..32]
        .iter()
        .flat_map(|w| w.to_le_bytes())
        .collect();
    // The public output alone cannot authenticate the remaining proof.
    *inner.seal.last_mut().unwrap() ^= 1;
    assert!(receipt.verify(image).is_err());
    fs::write(dir.join("verified-globals"), globals).unwrap();
}
