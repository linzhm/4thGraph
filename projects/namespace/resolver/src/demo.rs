use crate::{
    ledger::Ledger,
    proof::{self, Record, RecordKey},
    service::{self, QueryRequest, QuerySignatures},
    sync::SyncIndex,
    types::*,
    Request,
};
use k256::ecdsa::{signature::hazmat::PrehashSigner, Signature as EcdsaSignature, SigningKey};
use serde_json::{json, Value};

struct Scenario {
    policy: Policy,
    blocks: Vec<Block>,
    key: RecordKey,
    old_zone: Vec<Record>,
    new_zone: Vec<Record>,
    reclaimed_zone: Vec<Record>,
}

fn fixture_key(index: u8) -> SigningKey {
    SigningKey::from_slice(&[index; 32]).expect("deterministic test key")
}

fn key_string(key: &SigningKey) -> String {
    hex::encode(key.verifying_key().to_encoded_point(true))
}

fn sign_digest(key: &SigningKey, digest: Id) -> String {
    let signature: EcdsaSignature = key.sign_prehash(&digest.0).expect("test signature");
    let signature = signature.normalize_s().unwrap_or(signature);
    hex::encode(signature.to_bytes())
}

fn signed(root: Id, body: Body, keys: &[&SigningKey]) -> Transaction {
    let digest = Transaction::signing_digest(root, &body);
    let mut signatures: Vec<_> = keys
        .iter()
        .map(|key| Signature {
            key: key_string(key),
            signature: sign_digest(key, digest),
        })
        .collect();
    signatures.sort_by(|left, right| left.key.cmp(&right.key));
    Transaction { body, signatures }
}

fn seed(index: u8) -> Outpoint {
    Outpoint {
        txid: Id([index; 32]),
        vout: 0,
    }
}

fn coin(owner: &str, satoshis: u64) -> Output {
    Output::Coin {
        owner: owner.into(),
        satoshis,
    }
}

fn lease(owner: &str, expiry: u32, generation: u64, zone: Id) -> Output {
    Output::Lease {
        label: "pay".into(),
        generation,
        owner: owner.into(),
        expiry,
        zone,
        satoshis: 546,
    }
}

fn previous(root: Id, tx: &Transaction, vout: u32) -> Outpoint {
    Outpoint {
        txid: tx.id(root),
        vout,
    }
}

fn scenario() -> Result<Scenario> {
    let registrar = key_string(&fixture_key(1));
    let alice = fixture_key(2);
    let bob = fixture_key(3);
    let eve = fixture_key(4);
    let alice_pk = key_string(&alice);
    let bob_pk = key_string(&bob);
    let eve_pk = key_string(&eve);
    let policy = Policy {
        network: "reference".into(),
        anchor: Id([0x80; 32]),
        anchor_height: 100,
        opens: 101,
        term: 8,
        renewal_window: 3,
        reclaim_delay: 2,
        recipient: registrar.clone(),
        prices: vec![
            Price {
                delay: 0,
                satoshis: 600,
            },
            Price {
                delay: 1,
                satoshis: 300,
            },
            Price {
                delay: 3,
                satoshis: 100,
            },
        ],
        initial: vec![
            Entry {
                outpoint: seed(10),
                output: Output::Free {
                    label: "pay".into(),
                    satoshis: 546,
                },
            },
            Entry {
                outpoint: seed(11),
                output: Output::Free {
                    label: "shop".into(),
                    satoshis: 546,
                },
            },
            Entry {
                outpoint: seed(12),
                output: coin(&alice_pk, 2_000),
            },
            Entry {
                outpoint: seed(13),
                output: coin(&bob_pk, 2_000),
            },
            Entry {
                outpoint: seed(14),
                output: coin(&eve_pk, 2_000),
            },
        ],
    };
    let key = RecordKey {
        relative: "api".into(),
        kind: "KEY".into(),
    };
    let old_zone = vec![Record {
        key: key.clone(),
        value: alice_pk.clone(),
    }];
    let new_zone = vec![Record {
        key: key.clone(),
        value: bob_pk.clone(),
    }];
    let reclaimed_zone = vec![Record {
        key: key.clone(),
        value: eve_pk.clone(),
    }];
    let old_root = proof::zone_root(&old_zone)?;
    let root = policy.root();

    let claim = signed(
        root,
        Body {
            operation: Operation::Claim {
                tier: 1,
                start: 102,
            },
            inputs: vec![seed(10), seed(12)],
            outputs: vec![
                lease(&alice_pk, 110, 1, old_root),
                coin(&registrar, 300),
                coin(&alice_pk, 1_690),
            ],
        },
        &[&alice],
    );
    let renew = signed(
        root,
        Body {
            operation: Operation::Renew,
            inputs: vec![previous(root, &claim, 0), previous(root, &claim, 2)],
            outputs: vec![
                lease(&alice_pk, 118, 1, old_root),
                coin(&registrar, 100),
                coin(&alice_pk, 1_580),
            ],
        },
        &[&alice],
    );
    let transfer = signed(
        root,
        Body {
            operation: Operation::Transfer { price: 500 },
            inputs: vec![previous(root, &renew, 0), seed(13)],
            outputs: vec![
                lease(&bob_pk, 118, 1, old_root),
                coin(&alice_pk, 500),
                coin(&bob_pk, 1_490),
            ],
        },
        &[&alice, &bob],
    );
    let update = signed(
        root,
        Body {
            operation: Operation::Update,
            inputs: vec![previous(root, &transfer, 0), previous(root, &transfer, 2)],
            outputs: vec![
                lease(&bob_pk, 118, 1, proof::zone_root(&new_zone)?),
                coin(&bob_pk, 1_480),
            ],
        },
        &[&bob],
    );
    let reclaim = signed(
        root,
        Body {
            operation: Operation::Claim {
                tier: 2,
                start: 123,
            },
            inputs: vec![previous(root, &update, 0), seed(14)],
            outputs: vec![
                lease(&eve_pk, 131, 2, proof::zone_root(&reclaimed_zone)?),
                coin(&registrar, 100),
                coin(&eve_pk, 1_890),
            ],
        },
        &[&eve],
    );
    let mut events = std::collections::BTreeMap::from([
        (102, claim),
        (107, renew),
        (108, transfer),
        (109, update),
        (123, reclaim),
    ]);
    let mut tip = policy.anchor;
    let blocks = (101..=123)
        .map(|height| {
            let block = Block {
                previous: tip,
                height,
                transactions: events.remove(&height).into_iter().collect(),
            };
            tip = block.id(root);
            block
        })
        .collect();
    Ok(Scenario {
        policy,
        blocks,
        key,
        old_zone,
        new_zone,
        reclaimed_zone,
    })
}

impl Scenario {
    fn view(&self, height: u32) -> Result<Ledger> {
        let blocks = &self.blocks[..(height - 100) as usize];
        let target = blocks
            .last()
            .map(|block| block.id(self.policy.root()))
            .unwrap_or(self.policy.anchor);
        Ledger::replay(self.policy.clone(), blocks, target)
    }
}

pub fn role_fixture() -> Result<Value> {
    let fixture = scenario()?;
    let root = fixture.policy.root();
    let mut targets = std::collections::BTreeMap::from([(
        fixture.policy.anchor_height.to_string(),
        fixture.policy.anchor,
    )]);
    targets.extend(
        fixture
            .blocks
            .iter()
            .map(|block| (block.height.to_string(), block.id(root))),
    );
    Ok(json!({
        "policy": fixture.policy,
        "blocks": fixture.blocks,
        "targets": targets,
        "query": fixture.key,
        "old_zone": fixture.old_zone,
        "new_zone": fixture.new_zone,
        "reclaimed_zone": fixture.reclaimed_zone,
    }))
}

pub fn example() -> Result<Request> {
    let fixture = scenario()?;
    let updated = fixture.view(109)?;
    Ok(Request::Prove {
        policy: fixture.policy,
        blocks: fixture.blocks.into_iter().take(9).collect(),
        target: updated.block,
        label: "pay".into(),
        query: Some(fixture.key),
        records: Some(fixture.new_zone),
    })
}

pub fn run() -> Result<Value> {
    let fixture = scenario()?;
    let original = fixture.view(102)?;
    let updated = fixture.view(109)?;
    let expired = fixture.view(118)?;
    let reclaimed = fixture.view(123)?;
    let stale = original.prove("pay", Some(&fixture.key), Some(&fixture.old_zone))?;
    let current = updated.prove("pay", Some(&fixture.key), Some(&fixture.new_zone))?;
    let past_due = expired.prove("pay", Some(&fixture.key), None)?;
    let new_claim = reclaimed.prove("pay", Some(&fixture.key), Some(&fixture.reclaimed_zone))?;
    let stale_rejected =
        proof::verify(updated.checkpoint(), "pay", Some(&fixture.key), &stale).is_err();
    Ok(json!({
        "profile": "reference",
        "current": proof::verify(updated.checkpoint(), "pay", Some(&fixture.key), &current)?,
        "expired": proof::verify(expired.checkpoint(), "pay", Some(&fixture.key), &past_due)?,
        "reallocated": proof::verify(reclaimed.checkpoint(), "pay", Some(&fixture.key), &new_claim)?,
        "stale_proof_rejected": stale_rejected,
        "checkpoint": updated.checkpoint(),
    }))
}

pub fn maintenance() -> Result<Value> {
    let fixture = scenario()?;
    let before = fixture.view(107)?.checkpoint();
    let current = fixture.view(109)?;
    let checkpoint = current.checkpoint();
    let mut cache = SyncIndex::from_retained(fixture.policy.clone(), &fixture.blocks[..7], before)?;
    let stale = cache
        .ledger()
        .prove("pay", Some(&fixture.key), Some(&fixture.old_zone))?;
    let provider = fixture_key(6);
    let consumer = fixture_key(7);
    let mut request = QueryRequest {
        checkpoint,
        label: "pay".into(),
        query: Some(fixture.key.clone()),
        nonce: Id([42; 32]),
        provider: key_string(&fixture_key(5)),
        consumer: key_string(&consumer),
        fee_satoshis: 123,
    };
    let stale_rejected = service::prepare(&request, &stale, None).is_err();
    request.provider = key_string(&provider);
    let fresh = current.prove("pay", Some(&fixture.key), Some(&fixture.new_zone))?;
    let signatures = query_signatures(&request, &fresh, &provider, &consumer)?;
    let receipt = service::verify(&request, &fresh, &signatures)?;
    let sync = cache.synchronize(before, &fixture.blocks[7..9], checkpoint.block)?;
    let caught_up = cache
        .ledger()
        .prove("pay", Some(&fixture.key), Some(&fixture.new_zone))?;
    let recovered = service::prepare(&request, &caught_up, None)?;
    Ok(json!({
        "profile": "reference",
        "stale_rejected": stale_rejected,
        "query_receipt": receipt,
        "fixture_signed_receipt": Request::VerifyQuery {
            request: Box::new(request),
            proof: Box::new(fresh),
            signatures,
        },
        "sync": sync,
        "same_result_after_pull": recovered.result_digest == receipt.result_digest,
    }))
}

fn query_signatures(
    request: &QueryRequest,
    proof: &proof::Proof,
    provider: &SigningKey,
    consumer: &SigningKey,
) -> Result<QuerySignatures> {
    let prepared = service::prepare(request, proof, None)?;
    let delivery = sign_digest(provider, prepared.provider_digest);
    let accepted = service::prepare(request, proof, Some(&delivery))?
        .consumer_digest
        .ok_or("missing consumer digest")?;
    Ok(QuerySignatures {
        provider: delivery,
        consumer: sign_digest(consumer, accepted),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use proof::Lookup;

    fn changed_view(mut fixture: Scenario, mutate: impl FnOnce(&mut Scenario)) -> Result<Ledger> {
        mutate(&mut fixture);
        let root = fixture.policy.root();
        let mut tip = fixture.policy.anchor;
        for block in &mut fixture.blocks {
            block.previous = tip;
            tip = block.id(root);
        }
        Ledger::replay(fixture.policy, &fixture.blocks, tip)
    }

    #[test]
    fn complete_lifecycle_and_stale_proof() {
        let report = run().unwrap();
        assert_eq!(report["current"]["status"], "record");
        assert_eq!(report["expired"]["status"], "expired");
        assert_eq!(report["reallocated"]["entry"]["output"]["generation"], 2);
        assert_eq!(report["stale_proof_rejected"], true);
    }

    #[test]
    fn missed_transfer_push_falls_back_to_current_provider_and_recovers_by_pull() {
        let report = maintenance().unwrap();
        assert_eq!(report["stale_rejected"], true);
        assert_eq!(report["same_result_after_pull"], true);
        assert_eq!(
            report["query_receipt"]["provider"],
            key_string(&fixture_key(6))
        );
        assert_eq!(report["sync"]["previous"]["height"], 107);
        assert_eq!(report["sync"]["checkpoint"]["height"], 109);
        assert_eq!(report["sync"]["applied_blocks"], 2);
    }

    #[test]
    fn query_receipt_binds_paid_provider_and_request_after_switching() {
        let fixture = scenario().unwrap();
        let index = fixture.view(109).unwrap();
        let proof = index.prove("pay", None, None).unwrap();
        let a = fixture_key(5);
        let b = fixture_key(6);
        let consumer = fixture_key(7);
        let mut request = QueryRequest {
            checkpoint: index.checkpoint(),
            label: "pay".into(),
            query: None,
            nonce: Id([99; 32]),
            provider: key_string(&a),
            consumer: key_string(&consumer),
            fee_satoshis: 123,
        };
        let first = service::prepare(&request, &proof, None).unwrap();
        let signatures = query_signatures(&request, &proof, &a, &consumer).unwrap();
        assert!(service::verify(&request, &proof, &signatures).is_ok());

        request.provider = key_string(&b);
        let next = service::prepare(&request, &proof, None).unwrap();
        assert_eq!(first.request_id, next.request_id);
        assert_ne!(first.provider_digest, next.provider_digest);
        assert!(service::verify(&request, &proof, &signatures).is_err());
        let switched_signatures = query_signatures(&request, &proof, &b, &consumer).unwrap();
        assert!(service::verify(&request, &proof, &switched_signatures).is_ok());

        request.provider = key_string(&a);
        request.fee_satoshis += 1;
        assert!(service::verify(&request, &proof, &signatures).is_err());
        request.fee_satoshis -= 1;
        request.nonce = Id([100; 32]);
        assert!(service::verify(&request, &proof, &signatures).is_err());
    }

    #[test]
    fn lower_tier_cannot_be_used_early_even_with_valid_buyer_signature() {
        let result = changed_view(scenario().unwrap(), |fixture| {
            let mut body = fixture.blocks[1].transactions[0].body.clone();
            body.operation = Operation::Claim {
                tier: 2,
                start: 102,
            };
            body.outputs[1] = coin(&fixture.policy.recipient, 100);
            fixture.blocks[1].transactions =
                vec![signed(fixture.policy.root(), body, &[&fixture_key(2)])];
        });
        assert!(result
            .err()
            .unwrap()
            .contains("invalid generation, price height or initial lease"));
    }

    #[test]
    fn wrong_payment_fails_even_with_valid_buyer_signature() {
        let result = changed_view(scenario().unwrap(), |fixture| {
            let mut body = fixture.blocks[1].transactions[0].body.clone();
            body.outputs[1] = coin(&key_string(&fixture_key(2)), 300);
            fixture.blocks[1].transactions =
                vec![signed(fixture.policy.root(), body, &[&fixture_key(2)])];
        });
        assert!(result.err().unwrap().contains("required payment"));
    }

    #[test]
    fn competing_claim_has_one_actual_input() {
        let result = changed_view(scenario().unwrap(), |fixture| {
            let mut body = fixture.blocks[1].transactions[0].body.clone();
            body.inputs[1] = seed(13);
            body.outputs[2] = coin(&key_string(&fixture_key(3)), 1_680);
            let competing = signed(fixture.policy.root(), body, &[&fixture_key(3)]);
            fixture.blocks[1].transactions.push(competing);
        });
        assert!(result.err().unwrap().contains("already spent"));
    }

    #[test]
    fn record_and_name_absence_require_the_correct_current_root() {
        let fixture = scenario().unwrap();
        let view = fixture.view(109).unwrap();
        let missing = RecordKey {
            relative: "other".into(),
            kind: "KEY".into(),
        };
        let proof = view
            .prove("pay", Some(&missing), Some(&fixture.new_zone))
            .unwrap();
        assert!(matches!(
            proof::verify(view.checkpoint(), "pay", Some(&missing), &proof).unwrap(),
            Lookup::RecordAbsent { .. }
        ));
        assert!(proof::verify(view.checkpoint(), "pay", Some(&fixture.key), &proof).is_err());
        assert!(view.prove("pay", Some(&fixture.key), None).is_err());
        assert!(view
            .prove("pay", Some(&fixture.key), Some(&fixture.old_zone))
            .is_err());
        let proof = view.prove("other", None, None).unwrap();
        assert_eq!(
            proof::verify(view.checkpoint(), "other", None, &proof).unwrap(),
            Lookup::NameAbsent
        );
    }

    #[test]
    fn target_block_binds_the_replayed_data() {
        let mut fixture = scenario().unwrap();
        let last_before_change = fixture.blocks[8].id(fixture.policy.root());
        fixture.blocks[8].transactions.clear();
        let result = Ledger::replay(fixture.policy, &fixture.blocks[..9], last_before_change);
        assert!(result
            .err()
            .unwrap()
            .contains("do not match the selected target"));
    }

    #[test]
    fn prepare_uses_same_effects_and_signers_as_replay() {
        let fixture = scenario().unwrap();
        let view = fixture.view(107).unwrap();
        let transaction = &fixture.blocks[7].transactions[0];
        let (height, digest, signers) = view.prepare(&transaction.body).unwrap();
        assert_eq!(height, 108);
        assert_eq!(
            digest,
            Transaction::signing_digest(view.namespace, &transaction.body)
        );
        assert!(signers
            .iter()
            .copied()
            .eq(transaction.signatures.iter().map(|sig| sig.key.as_str())));
        assert!(fixture.view(108).is_ok());
    }

    #[test]
    fn authorized_signature_cannot_be_reused_for_other_delivery_key() {
        let result = changed_view(scenario().unwrap(), |fixture| {
            let claim = &mut fixture.blocks[1].transactions[0];
            let Output::Lease { owner, .. } = &mut claim.body.outputs[0] else {
                unreachable!("fixture claim creates a lease")
            };
            *owner = key_string(&fixture_key(3));
        });
        assert!(result
            .err()
            .unwrap()
            .contains("invalid transaction authorization"));
    }

    #[test]
    fn delayed_confirmation_cannot_extend_lease_or_sell_an_expired_term() {
        let mut fixture = scenario().unwrap();
        let original = fixture.blocks[1].transactions.remove(0);
        for block in &mut fixture.blocks {
            block.transactions.clear();
        }
        fixture.blocks.truncate(9);
        fixture.blocks[8].transactions.push(original.clone());
        let late = changed_view(scenario().unwrap(), |original| *original = fixture).unwrap();
        let entry = late.entry("pay").unwrap();
        assert!(matches!(entry.output, Output::Lease { expiry: 110, .. }));
        let mut fixture = scenario().unwrap();
        for block in &mut fixture.blocks {
            block.transactions.clear();
        }
        fixture.blocks.truncate(10);
        fixture.blocks[9].transactions.push(original);
        let expired_sale = changed_view(scenario().unwrap(), |original| *original = fixture);
        assert!(expired_sale
            .err()
            .unwrap()
            .contains("invalid generation, price height or initial lease"));
    }
}
