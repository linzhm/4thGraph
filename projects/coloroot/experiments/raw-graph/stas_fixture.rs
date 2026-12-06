//! Deterministic same-shape comparison using the pinned Bittoku SDK.
use std::collections::BTreeMap;
use std::{env, fs};

use bsv_primitives::{chainhash::Hash, ec::PrivateKey, hash::hash160};
use bsv_script::{Address, Network, Script};
use bsv_tokens::{
    build_stas3_base_tx, build_stas3_issue_txs, build_stas3_merge_tx, stas3_verify_input,
    Authority, EngineRevision, SigningKey, Stas3BaseConfig, Stas3Flags, Stas3IssueConfig,
    Stas3IssueOutput, Stas3IssueTxs, Stas3MergeConfig, Stas3OutputParams, Stas3SpendType, TokenId,
    TokenInput, TokenScheme,
};
use bsv_transaction::{template::p2pkh, Transaction, TransactionInput, TransactionOutput};
use serde_json::json;

const FEE_RATE: u64 = 500;
const SUPPLY: u64 = 10_000;

fn key(index: u8) -> PrivateKey {
    // Public fixture keys. Never fund with real coins.
    PrivateKey::from_bytes(&[index; 32]).unwrap()
}

fn pkh(key: &PrivateKey) -> [u8; 20] {
    hash160(&key.pub_key().to_compressed())
}

fn lock(key: &PrivateKey) -> Script {
    p2pkh::lock(&Address::from_public_key_hash(&pkh(key), Network::Mainnet)).unwrap()
}

fn funding(index: u8, owner: &PrivateKey) -> Transaction {
    let mut tx = Transaction::new();
    let mut input = TransactionInput::new();
    input.source_txid = [index; 32];
    tx.add_input(input);
    tx.add_output(TransactionOutput {
        satoshis: 50_000,
        locking_script: lock(owner),
        change: false,
    });
    tx
}

fn token_input(parent: &Transaction, vout: u32, owner: &PrivateKey) -> TokenInput {
    let output = &parent.outputs[vout as usize];
    TokenInput {
        txid: Hash::from_bytes(&parent.tx_id()).unwrap(),
        vout,
        satoshis: output.satoshis,
        locking_script: output.locking_script.clone(),
        signing_key: SigningKey::Single(owner.clone()),
    }
}

fn destination(units: u64, owner: &PrivateKey, issuer: &PrivateKey) -> Stas3OutputParams {
    Stas3OutputParams {
        satoshis: units,
        owner_pkh: pkh(owner),
        redemption_pkh: pkh(issuer),
        frozen: false,
        flags: Stas3Flags::default(),
        service_fields: vec![],
        optional_data: vec![],
        action_data: None,
    }
}

fn payment(
    input: TokenInput,
    fee: &Transaction,
    sponsor: &PrivateKey,
    destinations: Vec<Stas3OutputParams>,
) -> Transaction {
    build_stas3_base_tx(&Stas3BaseConfig {
        token_inputs: vec![input],
        fee_txid: Hash::from_bytes(&fee.tx_id()).unwrap(),
        fee_vout: 0,
        fee_satoshis: fee.outputs[0].satoshis,
        fee_locking_script: fee.outputs[0].locking_script.clone(),
        fee_private_key: sponsor.clone(),
        destinations,
        spend_type: Stas3SpendType::Transfer,
        fee_rate: FEE_RATE,
    })
    .unwrap()
}

fn merge_tail(unlock: &Script, partner: &Transaction, vout: usize) -> Script {
    // STAS v0.2.4 §8.1. Plain merge reconstructs the other parent from pieces
    // separated by the common asset tail. SDK 825a824 emits the regular slot
    // for the merge builder, so replace that slot and retain its signatures.
    let asset = &partner.outputs[vout].locking_script.to_bytes()[22..];
    let raw = partner.to_bytes();
    let mut tail = Script::new();
    tail.append_opcodes(&[if vout == 0 { 0 } else { 0x50 + vout as u8 }])
        .unwrap();
    let mut pieces = Vec::new();
    let mut rest = raw.as_slice();
    while let Some(start) = rest.windows(asset.len()).position(|window| window == asset) {
        pieces.push(&rest[..start]);
        rest = &rest[start + asset.len()..];
    }
    pieces.push(rest);
    assert!((2..=7).contains(&pieces.len()));
    for piece in pieces.iter().rev() {
        tail.append_push_data(piece).unwrap();
    }
    tail.append_opcodes(&[0x50 + pieces.len() as u8]).unwrap();

    let chunks = unlock.chunks().unwrap();
    let marker = chunks.len() - 5;
    let mut result = Script::new();
    for (i, chunk) in chunks.into_iter().enumerate() {
        if i == marker {
            result = Script::from_bytes(&[result.to_bytes(), tail.to_bytes()].concat());
        } else if let Some(data) = chunk.data {
            result.append_push_data(&data).unwrap();
        } else {
            result.append_opcodes(&[chunk.op]).unwrap();
        }
    }
    result
}

fn merge_payment(
    left: &Transaction,
    right: &Transaction,
    fee: &Transaction,
    left_owner: &PrivateKey,
    right_owner: &PrivateKey,
    sponsor: &PrivateKey,
    recipient: &PrivateKey,
    issuer: &PrivateKey,
) -> Transaction {
    build_stas3_merge_tx(Stas3MergeConfig {
        token_inputs: [
            token_input(left, 0, left_owner),
            token_input(right, 0, right_owner),
        ],
        fee_txid: Hash::from_bytes(&fee.tx_id()).unwrap(),
        fee_vout: 0,
        fee_satoshis: fee.outputs[0].satoshis,
        fee_locking_script: lock(&sponsor),
        fee_private_key: sponsor.clone(),
        destinations: vec![destination(SUPPLY, recipient, issuer)],
        fee_rate: FEE_RATE,
    })
    .unwrap()
}

fn bind_merge(mut merge: Transaction, left: &Transaction, right: &Transaction) -> Transaction {
    for (i, parent) in [right, left].into_iter().enumerate() {
        let unlock = merge.inputs[i].unlocking_script.as_ref().unwrap();
        merge.inputs[i].unlocking_script = Some(merge_tail(unlock, parent, 0));
    }
    merge
}

fn issue(funds: &Transaction, issuer: &PrivateKey, owner: &PrivateKey) -> Stas3IssueTxs {
    build_stas3_issue_txs(&Stas3IssueConfig {
        scheme: TokenScheme {
            name: "ColorRoot comparison".into(),
            token_id: TokenId::from_pkh(pkh(issuer)),
            symbol: "CMP".into(),
            satoshis_per_token: 1,
            freeze: false,
            confiscation: false,
            is_divisible: true,
            authority: Authority {
                m: 1,
                public_keys: vec![hex::encode(issuer.pub_key().to_compressed())],
            },
        },
        funding_txid: Hash::from_bytes(&funds.tx_id()).unwrap(),
        funding_vout: 0,
        funding_satoshis: funds.outputs[0].satoshis,
        funding_locking_script: lock(&issuer),
        funding_key: SigningKey::Single(issuer.clone()),
        outputs: vec![Stas3IssueOutput {
            satoshis: SUPPLY,
            owner_pkh: pkh(owner),
            flags: Stas3Flags::default(),
            action_data: None,
        }],
        fee_rate: FEE_RATE,
    })
    .unwrap()
}

#[test]
fn build_comparison_graph() {
    let template = fs::read_to_string(env::var("STAS_TEMPLATE").unwrap()).unwrap();
    let body = template
        .split_once("> <2nd variable field> ")
        .unwrap()
        .1
        .split_once("OP_RETURN <")
        .unwrap()
        .0
        .to_owned()
        + "OP_RETURN";
    let assembled = Script::from_asm(&body).unwrap();
    assert_eq!(
        assembled.to_bytes(),
        EngineRevision::V0_0_9.template_bytes()
    );

    let (issuer, alice, bob, review, sponsor) = (key(1), key(2), key(3), key(4), key(5));
    let funds = funding(0x80, &issuer);
    let issuance = issue(&funds, &issuer, &alice);

    let mut graph = BTreeMap::new();
    let mut cases = BTreeMap::new();
    let mut fees = (0x81..=0x8a).map(|i| funding(i, &sponsor));
    graph.insert(funds.tx_id_hex(), funds.to_hex());
    let preparation = issuance.contract_tx;
    let mint = issuance.issue_tx;

    let mut record = |name: &str, tx: &Transaction, parents: &[&Transaction]| {
        let verdicts: Vec<_> = tx
            .inputs
            .iter()
            .zip(parents)
            .enumerate()
            .map(|(i, (input, parent))| {
                assert_eq!(input.source_txid, parent.tx_id());
                let prev = &parent.outputs[input.source_tx_out_index as usize];
                stas3_verify_input(tx, i, &prev.locking_script, prev.satoshis)
                    .map_or_else(|err| json!({"error": err.to_string()}), |_| json!(true))
            })
            .collect();
        for parent in parents {
            graph.insert(parent.tx_id_hex(), parent.to_hex());
        }
        graph.insert(tx.tx_id_hex(), tx.to_hex());
        cases.insert(
            name.to_owned(),
            json!({"txid": tx.tx_id_hex(), "sdk_script": verdicts}),
        );
    };
    record("preparation", &preparation, &[&funds]);
    record("issuance", &mint, &[&preparation, &preparation]);

    let fee = fees.next().unwrap();
    let full = payment(
        token_input(&mint, 0, &alice),
        &fee,
        &sponsor,
        vec![destination(SUPPLY, &bob, &issuer)],
    );
    record("full", &full, &[&mint, &fee]);
    let fee = fees.next().unwrap();
    let onward = payment(
        token_input(&full, 0, &bob),
        &fee,
        &sponsor,
        vec![destination(SUPPLY, &alice, &issuer)],
    );
    record("respend", &onward, &[&full, &fee]);
    let fee = fees.next().unwrap();
    let split = payment(
        token_input(&onward, 0, &alice),
        &fee,
        &sponsor,
        vec![
            destination(4_000, &alice, &issuer),
            destination(6_000, &bob, &issuer),
        ],
    );
    record("split", &split, &[&onward, &fee]);
    let fee = fees.next().unwrap();
    let left = payment(
        token_input(&split, 0, &alice),
        &fee,
        &sponsor,
        vec![destination(4_000, &review, &issuer)],
    );
    record("left-parent", &left, &[&split, &fee]);
    let fee = fees.next().unwrap();
    let right = payment(
        token_input(&split, 1, &bob),
        &fee,
        &sponsor,
        vec![destination(6_000, &bob, &issuer)],
    );
    record("right-parent", &right, &[&split, &fee]);

    let fee = fees.next().unwrap();
    let sdk_merge = merge_payment(
        &left, &right, &fee, &review, &bob, &sponsor, &alice, &issuer,
    );
    record("sdk-merge", &sdk_merge, &[&left, &right, &fee]);
    let merge = bind_merge(sdk_merge, &left, &right);
    record("merge", &merge, &[&left, &right, &fee]);
    let mut previous = merge;
    for hop in 1..=4 {
        let (from, to) = if hop % 2 == 1 {
            (&alice, &bob)
        } else {
            (&bob, &alice)
        };
        let fee = fees.next().unwrap();
        let tx = payment(
            token_input(&previous, 0, from),
            &fee,
            &sponsor,
            vec![destination(SUPPLY, to, &issuer)],
        );
        record(&format!("depth-{hop}"), &tx, &[&previous, &fee]);
        previous = tx;
    }
    let remote_funds = funding(0x91, &issuer);
    let remote = issue(&remote_funds, &issuer, &bob);
    record("foreign-preparation", &remote.contract_tx, &[&remote_funds]);
    record(
        "foreign-issuance",
        &remote.issue_tx,
        &[&remote.contract_tx, &remote.contract_tx],
    );
    let fee = funding(0x92, &sponsor);
    let remote_split = payment(
        token_input(&remote.issue_tx, 0, &bob),
        &fee,
        &sponsor,
        vec![
            destination(6_000, &bob, &issuer),
            destination(4_000, &alice, &issuer),
        ],
    );
    record("foreign-split", &remote_split, &[&remote.issue_tx, &fee]);
    let fee = funding(0x93, &sponsor);
    let remote_right = payment(
        token_input(&remote_split, 0, &bob),
        &fee,
        &sponsor,
        vec![destination(6_000, &bob, &issuer)],
    );
    record("foreign-right", &remote_right, &[&remote_split, &fee]);
    assert_eq!(
        remote_right.outputs[0].locking_script,
        right.outputs[0].locking_script
    );
    assert_eq!(remote_right.outputs[0].satoshis, right.outputs[0].satoshis);
    let fee = funding(0x94, &sponsor);
    let foreign_merge = merge_payment(
        &left,
        &remote_right,
        &fee,
        &review,
        &bob,
        &sponsor,
        &alice,
        &issuer,
    );
    let foreign_merge = bind_merge(foreign_merge, &left, &remote_right);
    record(
        "foreign-pool",
        &foreign_merge,
        &[&left, &remote_right, &fee],
    );
    fs::write(
        env::var("STAS_OUTPUT").unwrap(),
        serde_json::to_string(&json!({
            "transactions": graph, "cases": cases, "issuer_pkh": hex::encode(pkh(&issuer)),
            "engine_hex": hex::encode(assembled.to_bytes()),
            "owners": {"alice": hex::encode(pkh(&alice)), "bob": hex::encode(pkh(&bob)),
                       "review": hex::encode(pkh(&review))}
        }))
        .unwrap(),
    )
    .unwrap();
}
