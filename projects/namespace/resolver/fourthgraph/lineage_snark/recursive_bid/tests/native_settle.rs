//! Evaluate V8 directly. No receipt, proof or node acceptance is inferred.
use std::{env, fs, path::PathBuf};
use yns_recursive_bid::direct_namespace_fixed_delivery::{lineage::Lineage, transition, State};

#[test]
#[ignore = "run native_settle_v8.py to generate signed graph frames"]
fn actual_settlement_frontier() {
    let dir = PathBuf::from(env::var_os("YNS_HISTORY").unwrap());
    let read = |name: &str| fs::read(dir.join(name)).unwrap();
    let open = State::from_journal(&read("open").try_into().unwrap()).unwrap();
    let image = open.image();
    assert_eq!(transition(image, read("seed").as_slice(), None), Ok(open));
    let tip = transition(image, read("bids").as_slice(), Some(open)).unwrap();
    assert!(!tip.is_delivery());
    assert_eq!(tip.journal().as_slice(), read("frontier"));
    let delivery = read("delivery");
    let tail = [&[0u8, 0, 1][..], delivery.as_slice()].concat();
    assert!(transition(image, tail.as_slice(), Some(open)).is_err());
    let paid = transition(image, tail.as_slice(), Some(tip)).unwrap();
    let mut head = Lineage::start(paid, &delivery).unwrap();
    let statements = read("heads");
    assert_eq!(statements.len(), 400);
    for (i, expected) in statements.chunks_exact(100).enumerate() {
        if i > 0 {
            head = head.advance(&read(&(i - 1).to_string())).unwrap();
        }
        let (outpoint, output) = head.endpoint();
        assert_eq!(outpoint, expected[32..68]);
        assert_eq!(output, expected[68..]);
    }
}
