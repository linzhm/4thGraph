use std::{env, fs};

use bsv_primitives::{chainhash::Hash, ec::PrivateKey, hash::hash160};
use bsv_script::{Address, Network, Script};
use bsv_tokens::script::reader::read_locking_script;
use bsv_tokens::{
    build_stas3_freeze_tx, build_stas3_locking_script_with_engine, build_stas3_unfreeze_tx,
    stas3_verify_input, EngineRevision, SigningKey, Stas3BaseConfig, Stas3Flags, Stas3OutputParams,
    Stas3SpendType, TokenInput,
};
use bsv_transaction::{template::p2pkh, Transaction, TransactionInput, TransactionOutput};
use serde_json::{json, Value};

const AMOUNT: u64 = 10_000;
const SPONSOR_SATS: u64 = 30_000;
const FEE_RATE: u64 = 500;

fn key(tag: u8) -> PrivateKey {
    PrivateKey::from_bytes(&[tag; 32]).unwrap()
}
fn pkh(key: &PrivateKey) -> [u8; 20] {
    hash160(&key.pub_key().to_compressed())
}
fn funding(tag: u8, sats: u64, lock: Script) -> Transaction {
    let mut tx = Transaction::new();
    let mut input = TransactionInput::new();
    input.source_txid = [tag; 32];
    tx.add_input(input);
    tx.add_output(TransactionOutput {
        satoshis: sats,
        locking_script: lock,
        change: false,
    });
    tx
}

fn management(
    parent: &Transaction,
    fee: &Transaction,
    signer: &PrivateKey,
    sponsor: &PrivateKey,
    options: Stas3OutputParams,
    freeze: bool,
) -> Transaction {
    let input = &parent.outputs[0];
    let mut config = Stas3BaseConfig {
        token_inputs: vec![TokenInput {
            txid: Hash::from_bytes(&parent.tx_id()).unwrap(),
            vout: 0,
            satoshis: input.satoshis,
            locking_script: input.locking_script.clone(),
            signing_key: SigningKey::Single(signer.clone()),
        }],
        fee_txid: Hash::from_bytes(&fee.tx_id()).unwrap(),
        fee_vout: 0,
        fee_satoshis: fee.outputs[0].satoshis,
        fee_locking_script: fee.outputs[0].locking_script.clone(),
        fee_private_key: sponsor.clone(),
        destinations: vec![options],
        spend_type: Stas3SpendType::FreezeUnfreeze,
        fee_rate: FEE_RATE,
    };
    if freeze {
        build_stas3_freeze_tx(&mut config).unwrap()
    } else {
        build_stas3_unfreeze_tx(&mut config).unwrap()
    }
}

fn canonical_frozen_witness(mut tx: Transaction, holder: &[u8; 20]) -> Transaction {
    use bsv_tokens::template::stas3::encode_unlock_amount;
    // The pinned factory pushes the serialized OP_2 byte as data in slot 3.
    // The empty-var2 freeze needs the numeric push OP_2 itself. ForkID ALL
    // signatures remain valid because the candidate and previous outputs stay fixed.
    let mut prefix = Script::new();
    prefix
        .append_push_data(&encode_unlock_amount(AMOUNT))
        .unwrap();
    prefix.append_push_data(holder).unwrap();
    let offset = prefix.len();
    let raw = tx.inputs[0].unlocking_script.as_ref().unwrap().to_bytes();
    assert_eq!(&raw[..offset], prefix.to_bytes());
    assert_eq!(&raw[offset..offset + 2], &[0x01, 0x52]);
    let wire = [&raw[..offset], &[0x52], &raw[offset + 2..]].concat();
    tx.inputs[0].unlocking_script = Some(Script::from_bytes(&wire));
    tx
}

fn record(tx: &Transaction, parent: &Transaction, fee: &Transaction, expected: bool) -> Value {
    let prev = [parent, fee];
    let sdk: Vec<_> = prev
        .iter()
        .enumerate()
        .map(|(i, p)| {
            let output = &p.outputs[0];
            let result = stas3_verify_input(tx, i, &output.locking_script, output.satoshis);
            assert_eq!(result.is_ok(), i == 1 || expected, "input {i}: {result:?}");
            json!({"accepted": result.is_ok(), "error": result.err().map(|e| e.to_string())})
        })
        .collect();
    let output = &tx.outputs[0];
    assert_eq!(output.satoshis, AMOUNT);
    assert_eq!(
        tx.outputs[1].locking_script.to_bytes(),
        fee.outputs[0].locking_script.to_bytes()
    );
    json!({"raw_tx": hex::encode(tx.to_bytes()),
           "parents": prev.iter().map(|p| hex::encode(p.to_bytes())).collect::<Vec<_>>(),
           "expected": [expected, true], "sdk": sdk,
           "token_state_frozen": read_locking_script(output.locking_script.to_bytes()).stas3.unwrap().frozen })
}

#[test]
fn reproduce_stas_management() {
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
    let engine = EngineRevision::V0_0_9;
    assert_eq!(
        Script::from_asm(&body).unwrap().to_bytes(),
        engine.template_bytes()
    );
    let (owner, issuer, manager, sponsor) = (key(2), key(1), key(4), key(5));
    let freeze_auth = pkh(&manager).to_vec();
    let flags = Stas3Flags {
        freezable: true,
        ..Default::default()
    };
    let active = build_stas3_locking_script_with_engine(
        &pkh(&owner),
        &pkh(&issuer),
        None,
        false,
        &flags.encode(),
        engine,
        &[freeze_auth.clone()],
        &[],
    )
    .unwrap();
    let initial = funding(0x70, AMOUNT, active.clone());
    let sponsor_lock = p2pkh::lock(&Address::from_public_key_hash(
        &pkh(&sponsor),
        Network::Mainnet,
    ))
    .unwrap();
    let freeze_fee = funding(0x71, SPONSOR_SATS, sponsor_lock.clone());
    let unfreeze_fee = funding(0x72, SPONSOR_SATS, sponsor_lock);
    let options = Stas3OutputParams {
        satoshis: AMOUNT,
        owner_pkh: pkh(&owner),
        redemption_pkh: pkh(&issuer),
        frozen: false,
        flags,
        service_fields: vec![freeze_auth.clone()],
        optional_data: vec![],
        action_data: None,
    };
    let freeze_sdk = management(
        &initial,
        &freeze_fee,
        &manager,
        &sponsor,
        options.clone(),
        true,
    );
    let freeze = canonical_frozen_witness(freeze_sdk.clone(), &pkh(&owner));
    let unfreeze = management(
        &freeze,
        &unfreeze_fee,
        &manager,
        &sponsor,
        options.clone(),
        false,
    );
    let wrong_signer = canonical_frozen_witness(
        management(&initial, &freeze_fee, &owner, &sponsor, options, true),
        &pkh(&owner),
    );
    let active_wire = active.to_bytes();
    let mut frozen_wire = active_wire.to_vec();
    assert_eq!(frozen_wire[21], 0x00);
    frozen_wire[21] = 0x52;
    assert_eq!(frozen_wire, freeze.outputs[0].locking_script.to_bytes());
    assert_eq!(active_wire, unfreeze.outputs[0].locking_script.to_bytes());
    let report = json!({"sdk_revision": "825a8240063724deb2d2255bb979a5a553db490f",
        "template_revision":"38b334f988c600865a0b45804fc7cc18a54f6dd9", "engine":"0.0.9",
        "scope":"offline management Script replay using synthetic initial token and funding parents",
        "fee_rate_sats_per_kb": FEE_RATE, "token_satoshis": AMOUNT, "sponsor_satoshis": SPONSOR_SATS,
        "freeze_authority_pkh": hex::encode(freeze_auth), "holder_pkh": hex::encode(pkh(&owner)),
        "issuer_pkh": hex::encode(pkh(&issuer)), "var2_lock_bytes": {"active":"00","frozen":"52"},
        "cases": {"freeze_sdk_unmodified":record(&freeze_sdk,&initial,&freeze_fee,false),
                  "freeze":record(&freeze,&initial,&freeze_fee,true),
                  "unfreeze":record(&unfreeze,&freeze,&unfreeze_fee,true),
                  "wrong_signer":record(&wrong_signer,&initial,&freeze_fee,false)}});
    fs::write(
        env::var("STAS_OUTPUT").unwrap(),
        serde_json::to_vec_pretty(&report).unwrap(),
    )
    .unwrap();
}
