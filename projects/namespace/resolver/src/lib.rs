pub mod saved_owner;
pub mod signed_zone;
pub mod beef;
mod bsv_wire;
pub mod owner_step;
pub mod btp;
pub mod currentness;
pub mod delegation;
pub mod demo;
pub mod dns_zone;
pub mod leased_zone;
pub mod ledger;
pub mod proof;
pub mod service;
pub mod smt;
pub mod sync;
pub mod types;

#[cfg(all(target_arch = "wasm32", target_os = "wasi", feature = "app-reactor"))]
mod app_abi;

use ledger::Ledger;
use proof::{Proof, Record, RecordKey, ZoneProof};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest as _, Sha256};
use types::*;

#[derive(Serialize, Deserialize)]
#[serde(tag = "command", rename_all = "snake_case", deny_unknown_fields)]
pub enum Request {
    Replay {
        policy: Policy,
        blocks: Vec<Block>,
        target: Id,
    },
    Prepare {
        policy: Policy,
        blocks: Vec<Block>,
        target: Id,
        body: Body,
    },
    Prove {
        policy: Policy,
        blocks: Vec<Block>,
        target: Id,
        label: String,
        query: Option<RecordKey>,
        records: Option<Vec<Record>>,
    },
    ProveSnapshot {
        namespace: Id,
        block: Id,
        height: u32,
        entries: Vec<Entry>,
        label: String,
        query: Option<RecordKey>,
        records: Option<Vec<Record>>,
    },
    Verify {
        checkpoint: Checkpoint,
        label: String,
        query: Option<RecordKey>,
        proof: Box<Proof>,
    },
    ProveDelegation {
        scope: delegation::Scope,
        block: Id,
        height: u32,
        zones: Vec<delegation::Zone>,
        name: String,
        kind: String,
    },
    VerifyDelegation {
        scope: delegation::Scope,
        checkpoint: Checkpoint,
        name: String,
        kind: String,
        proof: Box<delegation::Proof>,
    },
    ProveLeasedZone {
        parent_records: Vec<Record>,
        child_records: Option<Vec<Record>>,
        name: String,
        kind: String,
    },
    VerifyLeasedZone {
        parent: leased_zone::Head,
        child: Option<leased_zone::Head>,
        name: String,
        kind: String,
        proof: Box<leased_zone::Proof>,
    },
    ProveZoneRecord {
        records: Vec<Record>,
        key: RecordKey,
    },
    VerifyZoneRecord {
        root: Id,
        key: RecordKey,
        proof: ZoneProof,
    },
    DnsZoneCommitment {
        rrsets: Vec<dns_zone::NamedRrset>,
    },
    ProveDnsZone {
        records: Vec<Record>,
        rrsets: Vec<dns_zone::NamedRrset>,
        relative: String,
        kind: dns_zone::Kind,
    },
    VerifyDnsZone {
        authority: leased_zone::Head,
        relative: String,
        kind: dns_zone::Kind,
        proof: Box<dns_zone::Proof>,
    },
    ProveSpendCheckpoint {
        coverage: currentness::Coverage,
        spends: Vec<currentness::Spend>,
        outpoints: Vec<Outpoint>,
    },
    #[cfg(not(target_arch = "wasm32"))]
    PrepareSpendWitnesses {
        coverage: currentness::Coverage,
        spends: Vec<currentness::Spend>,
    },
    #[cfg(not(target_arch = "wasm32"))]
    BuildSpendSnapshot {
        coverage: currentness::Coverage,
        spends: Vec<currentness::Spend>,
        #[serde(default)]
        outpoints: Vec<Outpoint>,
        #[serde(default)]
        include_witnesses: bool,
    },
    #[cfg(not(target_arch = "wasm32"))]
    ExtendSpendSnapshot {
        previous: currentness::Checkpoint,
        snapshot: currentness::Snapshot,
        extension: currentness::Coverage,
        spends: Vec<currentness::Spend>,
        #[serde(default)]
        outpoints: Vec<Outpoint>,
        #[serde(default)]
        include_witnesses: bool,
    },
    #[cfg(not(any(target_arch = "wasm32", target_os = "zkvm")))]
    SeedSpendIndex {
        index: std::path::PathBuf,
        guest_id: Id,
        statement: String,
        checkpoint: currentness::Checkpoint,
        snapshot: currentness::Snapshot,
    },
    #[cfg(not(any(target_arch = "wasm32", target_os = "zkvm")))]
    ExtendSpendIndex {
        index: std::path::PathBuf,
        guest_id: Id,
        prior_statement: String,
        statement: String,
        previous: currentness::Checkpoint,
        extension: currentness::Coverage,
        spends: Vec<currentness::Spend>,
        outpoints: Vec<Outpoint>,
    },
    #[cfg(not(any(target_arch = "wasm32", target_os = "zkvm")))]
    CommitSpendIndex {
        index: std::path::PathBuf,
        guest_id: Id,
        statement: String,
        checkpoint: currentness::Checkpoint,
        locator: Option<Id>,
    },
    #[cfg(not(any(target_arch = "wasm32", target_os = "zkvm")))]
    LookupSpendIndex {
        index: std::path::PathBuf,
        guest_id: Id,
        statement: String,
        checkpoint: currentness::Checkpoint,
        outpoints: Vec<Outpoint>,
    },
    VerifySpendCheckpoint {
        checkpoint: currentness::Checkpoint,
        query: currentness::Query,
        proof: currentness::Proof,
    },
    Synchronize {
        policy: Policy,
        retained: Vec<Block>,
        current: Checkpoint,
        common: Checkpoint,
        delta: Vec<Block>,
        target: Id,
    },
    PrepareQuery {
        request: Box<service::QueryRequest>,
        proof: Box<Proof>,
        delivery_signature: Option<String>,
    },
    VerifyQuery {
        request: Box<service::QueryRequest>,
        proof: Box<Proof>,
        signatures: service::QuerySignatures,
    },
    ZoneRoot {
        records: Vec<Record>,
    },
    WrapUpdateBtp {
        profile: String,
        txclean: String,
        payload: String,
    },
    UnwrapUpdateBtp {
        profile: String,
        txfull: String,
    },
    ExportBeef {
        view: beef::AcceptedView,
        events: Vec<beef::SourceEvent>,
        expected_txids: Option<Vec<String>>,
    },
    VerifyBeef {
        view: beef::AcceptedView,
        beef: String,
        expected_txids: Option<Vec<String>>,
    },
    Example,
    Demo,
    MaintenanceDemo,
    RoleDemoFixture,
}

#[cfg(not(any(target_arch = "wasm32", target_os = "zkvm")))]
fn spend_index_binding(image: Id, statement: &str) -> Result<currentness::persistent::Binding> {
    let mut public = [0; 136];
    hex::decode_to_slice(statement, &mut public)
        .map_err(|_| "invalid spend index public statement")?;
    currentness::persistent::Binding::new(image, &public)
}

fn require_btp_profile(profile: &str) -> Result<()> {
    if profile != btp::PROFILE {
        return Err("unsupported BTP carrier profile".into());
    }
    Ok(())
}

fn decode_btp_bytes(encoded: &str) -> Result<Vec<u8>> {
    if encoded.len() > btp::MAX_CARRIER_BYTES * 2 {
        return Err("BTP hexadecimal input exceeds the carrier limit".into());
    }
    if !encoded
        .bytes()
        .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
    {
        return Err("BTP input must use lowercase hexadecimal".into());
    }
    hex::decode(encoded).map_err(|_| "invalid BTP hexadecimal input".into())
}

fn decode_beef_bytes(encoded: &str) -> Result<Vec<u8>> {
    if encoded.len() > beef::MAX_BEEF_BYTES * 2 {
        return Err("BEEF hexadecimal input exceeds the package limit".into());
    }
    if !encoded
        .bytes()
        .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
    {
        return Err("BEEF input must use lowercase hexadecimal".into());
    }
    hex::decode(encoded).map_err(|_| "invalid BEEF hexadecimal input".into())
}

fn btp_response(txfull: &[u8], txclean: &[u8], payload: &[u8]) -> Value {
    fn txid(bytes: &[u8]) -> String {
        let mut hash = smt::hash(&smt::hash(bytes));
        hash.reverse();
        hex::encode(hash)
    }

    let mut carrier_hash = Sha256::new();
    carrier_hash.update(b"mosaic.btp.carrier.v1");
    carrier_hash.update((txfull.len() as u64).to_be_bytes());
    carrier_hash.update(txfull);
    json!({
        "profile": btp::PROFILE,
        "txfull": hex::encode(txfull),
        "txclean": hex::encode(txclean),
        "payload": hex::encode(payload),
        "output_indices": [],
        "carrier_ref": hex::encode(carrier_hash.finalize()),
        "txfull_txid": txid(txfull),
        "txclean_txid": txid(txclean),
        "message_id": hex::encode(smt::hash(payload)),
    })
}

pub fn run(request: Request) -> Result<Value> {
    let result = match request {
        Request::Replay {
            policy,
            blocks,
            target,
        } => {
            let ledger = Ledger::replay(policy, &blocks, target)?;
            json!(ledger.checkpoint())
        }
        Request::Prepare {
            policy,
            blocks,
            target,
            body,
        } => {
            let ledger = Ledger::replay(policy, &blocks, target)?;
            let (height, digest, signers) = ledger.prepare(&body)?;
            json!({
                "height": height,
                "reference_signature_digest": digest,
                "signers": signers,
            })
        }
        Request::Prove {
            policy,
            blocks,
            target,
            label,
            query,
            records,
        } => {
            let ledger = Ledger::replay(policy, &blocks, target)?;
            json!(ledger.prove(&label, query.as_ref(), records.as_deref())?)
        }
        Request::ProveSnapshot {
            namespace,
            block,
            height,
            entries,
            label,
            query,
            records,
        } => json!(proof::prove_snapshot(
            namespace,
            block,
            height,
            &entries,
            &label,
            query.as_ref(),
            records.as_deref()
        )?),
        Request::Verify {
            checkpoint,
            label,
            query,
            proof,
        } => {
            json!(proof::verify(checkpoint, &label, query.as_ref(), &proof)?)
        }
        Request::ProveDelegation {
            scope,
            block,
            height,
            zones,
            name,
            kind,
        } => json!(delegation::prove(
            &scope, block, height, &zones, &name, &kind
        )?),
        Request::VerifyDelegation {
            scope,
            checkpoint,
            name,
            kind,
            proof,
        } => json!(delegation::verify(
            &scope, checkpoint, &name, &kind, &proof
        )?),
        Request::ProveLeasedZone {
            parent_records,
            child_records,
            name,
            kind,
        } => json!(leased_zone::prove(
            &parent_records,
            child_records.as_deref(),
            &name,
            &kind
        )?),
        Request::VerifyLeasedZone {
            parent,
            child,
            name,
            kind,
            proof,
        } => json!(leased_zone::verify(
            &parent,
            child.as_ref(),
            &name,
            &kind,
            &proof
        )?),
        Request::ProveZoneRecord { records, key } => json!(proof::prove_zone_record(
            &proof::zone_leaves(&records)?,
            &records,
            &key
        )?),
        Request::VerifyZoneRecord { root, key, proof } => {
            proof::verify_zone_record(root, &key, &proof)?;
            match proof.value {
                Some(value) => json!({ "status": "record", "value": value }),
                None => json!({ "status": "record_absent" }),
            }
        }
        Request::DnsZoneCommitment { rrsets } => json!(dns_zone::commitment(rrsets)?),
        Request::ProveDnsZone {
            records,
            rrsets,
            relative,
            kind,
        } => {
            json!(dns_zone::prove(&records, rrsets, &relative, kind)?)
        }
        Request::VerifyDnsZone {
            authority,
            relative,
            kind,
            proof,
        } => {
            json!(dns_zone::verify(&authority, &relative, kind, *proof)?)
        }
        Request::ProveSpendCheckpoint {
            coverage,
            spends,
            outpoints,
        } => json!(currentness::prove(coverage, &spends, &outpoints)?),
        #[cfg(not(target_arch = "wasm32"))]
        Request::PrepareSpendWitnesses { coverage, spends } => {
            json!(currentness::prepare_witnesses(coverage, &spends)?)
        }
        #[cfg(not(target_arch = "wasm32"))]
        Request::BuildSpendSnapshot {
            coverage,
            spends,
            outpoints,
            include_witnesses,
        } => json!(currentness::build_snapshot(
            coverage,
            &spends,
            &outpoints,
            include_witnesses
        )?),
        #[cfg(not(target_arch = "wasm32"))]
        Request::ExtendSpendSnapshot {
            previous,
            snapshot,
            extension,
            spends,
            outpoints,
            include_witnesses,
        } => json!(currentness::extend_snapshot(
            previous,
            &snapshot,
            extension,
            &spends,
            &outpoints,
            include_witnesses
        )?),
        #[cfg(not(any(target_arch = "wasm32", target_os = "zkvm")))]
        Request::SeedSpendIndex {
            index,
            guest_id,
            statement,
            checkpoint,
            snapshot,
        } => {
            let binding = spend_index_binding(guest_id, &statement)?;
            json!(currentness::persistent::seed(
                &index, &binding, checkpoint, &snapshot
            )?)
        }
        #[cfg(not(any(target_arch = "wasm32", target_os = "zkvm")))]
        Request::ExtendSpendIndex {
            index,
            guest_id,
            prior_statement,
            statement,
            previous,
            extension,
            spends,
            outpoints,
        } => {
            let prior_binding = spend_index_binding(guest_id, &prior_statement)?;
            let binding = spend_index_binding(guest_id, &statement)?;
            json!(currentness::persistent::extend(
                &index,
                &prior_binding,
                previous,
                &binding,
                extension,
                &spends,
                &outpoints,
                true,
            )?)
        }
        #[cfg(not(any(target_arch = "wasm32", target_os = "zkvm")))]
        Request::CommitSpendIndex {
            index,
            guest_id,
            statement,
            checkpoint,
            locator,
        } => {
            let binding = spend_index_binding(guest_id, &statement)?;
            json!(currentness::persistent::commit(
                &index, &binding, checkpoint, locator
            )?)
        }
        #[cfg(not(any(target_arch = "wasm32", target_os = "zkvm")))]
        Request::LookupSpendIndex {
            index,
            guest_id,
            statement,
            checkpoint,
            outpoints,
        } => {
            let binding = spend_index_binding(guest_id, &statement)?;
            json!(currentness::persistent::lookup(
                &index, &binding, checkpoint, &outpoints
            )?)
        }
        Request::VerifySpendCheckpoint {
            checkpoint,
            query,
            proof,
        } => json!(currentness::verify(checkpoint, query, &proof)?),
        Request::Synchronize {
            policy,
            retained,
            current,
            common,
            delta,
            target,
        } => json!(sync::synchronize(
            policy, &retained, current, common, &delta, target
        )?),
        Request::PrepareQuery {
            request,
            proof,
            delivery_signature,
        } => json!(service::prepare(
            &request,
            &proof,
            delivery_signature.as_deref()
        )?),
        Request::VerifyQuery {
            request,
            proof,
            signatures,
        } => json!(service::verify(&request, &proof, &signatures)?),
        Request::ZoneRoot { records } => json!({ "zone": proof::zone_root(&records)? }),
        Request::WrapUpdateBtp {
            profile,
            txclean,
            payload,
        } => {
            require_btp_profile(&profile)?;
            let txclean = decode_btp_bytes(&txclean)?;
            let payload = decode_btp_bytes(&payload)?;
            let txfull = btp::wrap(&txclean, &payload)?;
            btp_response(&txfull, &txclean, &payload)
        }
        Request::UnwrapUpdateBtp { profile, txfull } => {
            require_btp_profile(&profile)?;
            let txfull = decode_btp_bytes(&txfull)?;
            let (txclean, payload) = btp::unwrap(&txfull)?;
            btp_response(&txfull, &txclean, &payload)
        }
        Request::ExportBeef {
            view,
            events,
            expected_txids,
        } => {
            let target = view.target.clone();
            let transaction_count = events.len();
            let payload = beef::export(view, events, expected_txids)?;
            json!({"target": target, "transaction_count": transaction_count, "beef": hex::encode(payload)})
        }
        Request::VerifyBeef {
            view,
            beef,
            expected_txids,
        } => {
            let target = view.target.clone();
            let expected_set_checked = expected_txids.is_some();
            let payload = decode_beef_bytes(&beef)?;
            let events = beef::verify(view, &payload, expected_txids)?;
            json!({"target": target, "events": events, "expected_set_checked": expected_set_checked})
        }
        Request::Example => json!(demo::example()?),
        Request::Demo => demo::run()?,
        Request::MaintenanceDemo => demo::maintenance()?,
        Request::RoleDemoFixture => demo::role_fixture()?,
    };
    Ok(result)
}
