//! Cross-language check on the actual compiled Lease, using the Python wire export.
use sha2::{Digest, Sha256};
use std::{env, fs, path::PathBuf};
use yns_recursive_bid::direct_namespace_fixed_delivery::{lineage::Lineage, transition, State};

// Recompute the fixture-only context independently from the V8 journal.
// This encoding is not a new public journal or a guest receipt.
fn check_statement(base: &Lineage, head: &Lineage, depth: u32, expected: &[u8]) {
    let j = base.delivery().journal();
    assert_eq!(head.delivery(), base.delivery());
    assert_eq!(&j[436..468], &Sha256::digest(b"ab")[..]);
    let (settle, initial) = base.endpoint();
    let mut context = Sha256::new();
    context.update(b"4thgraph/namespace/history-input/test-v1\0");
    context.update(&j[72..104]); // domain
    context.update(b"\x02ab");
    context.update(&j[136..172]); // root
    context.update(&j[468..504]); // allocated Free
    context.update(&j[276..308]); // round
    context.update(settle);
    context.update(initial);
    context.update(depth.to_le_bytes());
    let (point, output) = head.endpoint();
    assert_eq!(expected.len(), 100);
    assert_eq!(&context.finalize()[..], &expected[..32]);
    assert_eq!(&point, &expected[32..68]);
    assert_eq!(&output, &expected[68..]);
}

#[test]
#[ignore = "requires check_history_v8.py prepare and the synthetic wire export"]
fn compiled_lease_lineage() {
    let dir = PathBuf::from(env::var_os("YNS_HISTORY").unwrap());
    let read = |name: &str| fs::read(dir.join(name)).unwrap();
    let journal = |name: &str| State::from_journal(&read(name).try_into().unwrap()).unwrap();
    let settle = read("ab1.bin");
    let frame = &settle[3..];
    assert!(Lineage::start(journal("ac1.journal"), frame).is_err());
    let open = journal("ab0.journal");
    let image = open.image();
    assert_eq!(
        transition(image, read("ab0.bin").as_slice(), None),
        Ok(open)
    );
    let base = transition(image, settle.as_slice(), Some(open)).unwrap();
    assert_eq!(base, journal("ab1.journal"));
    let origin = Lineage::start(base, frame).unwrap();
    let mut head = origin.clone();
    let expected = read("statements");
    assert_eq!(expected.len(), 400);
    for (depth, statement) in expected.chunks_exact(100).enumerate() {
        if depth != 0 {
            let step = read(&format!("step{depth}"));
            head = head.advance(&step).unwrap();
            assert!(head.advance(&step).is_err());
        }
        check_statement(&origin, &head, depth as u32, statement);
    }

    // Alternative spend from that very same OPEN. Keep both native BID pairs
    // and every reimbursement and payout in the hashed transaction frames.
    let paid = transition(image, read("bids.bin").as_slice(), Some(open)).unwrap();
    assert_eq!(paid, journal("bids.journal"));
    assert!(Lineage::start(paid, frame).is_err());
    let origin = Lineage::start(paid, &read("delivery")).unwrap();
    let mut head = origin.clone();
    assert!(head.advance(&read("step1")).is_err());
    for i in 1..=3 {
        head = head.advance(&read(&format!("bid-step{i}"))).unwrap();
        let expected = read(&format!("bid-head{i}"));
        check_statement(&origin, &head, i, &expected);
    }
}
