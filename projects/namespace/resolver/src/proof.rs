use crate::ledger::Ledger;
use crate::{smt, types::*};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RecordKey {
    pub relative: String,
    pub kind: String,
}

impl RecordKey {
    pub(crate) fn digest(&self) -> Result<Id> {
        let relative = &self.relative;
        if (relative != "@" && (relative.len() > 253 || !relative.split('.').all(is_label)))
            || self.kind.is_empty()
            || self.kind.len() > 24
            || !self
                .kind
                .bytes()
                .all(|byte| byte.is_ascii_uppercase() || byte.is_ascii_digit())
        {
            return Err("invalid canonical record key".into());
        }
        Ok(commit("yns/reference/v1/record-key", self))
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Record {
    pub key: RecordKey,
    pub value: String,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ZoneProof {
    pub value: Option<String>,
    pub path: smt::Proof,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Proof {
    pub checkpoint: Checkpoint,
    pub entry: Option<Entry>,
    pub name_path: smt::Proof,
    pub record: Option<ZoneProof>,
}

#[derive(Debug, PartialEq, Serialize)]
#[serde(tag = "status", rename_all = "snake_case")]
pub enum Lookup<'a> {
    NameAbsent,
    Unallocated,
    Expired { expiry: u32 },
    Active { entry: &'a Entry },
    RecordAbsent { entry: &'a Entry },
    Record { entry: &'a Entry, value: &'a str },
}

pub(crate) fn zone_leaves(records: &[Record]) -> Result<BTreeMap<smt::Digest, smt::Digest>> {
    let mut leaves = BTreeMap::new();
    for record in records {
        let key = record.key.digest()?;
        if record.value.len() > 65_535 {
            return Err("record value is too long".into());
        }
        if leaves
            .insert(key.0, record_value(&record.value).0)
            .is_some()
        {
            return Err("duplicate canonical record key".into());
        }
    }
    Ok(leaves)
}

pub(crate) fn record_value(value: &str) -> Id {
    commit("yns/reference/v1/record-value", &value)
}

fn name_digest(label: &str) -> Id {
    commit("yns/reference/v1/name-key", &label)
}

fn state_value(entry: &Entry) -> Id {
    commit("yns/reference/v1/name-value", entry)
}

pub fn zone_root(records: &[Record]) -> Result<Id> {
    Ok(Id(smt::root(&zone_leaves(records)?)))
}

pub(crate) fn prove_zone_record(
    leaves: &BTreeMap<smt::Digest, smt::Digest>,
    records: &[Record],
    key: &RecordKey,
) -> Result<ZoneProof> {
    let value = records
        .iter()
        .find(|record| &record.key == key)
        .map(|record| record.value.clone());
    Ok(ZoneProof {
        value,
        path: smt::prove(leaves, key.digest()?.0),
    })
}

/// The caller supplies the Zone root authenticated for the requested authority.
pub(crate) fn verify_zone_record(root: Id, key: &RecordKey, proof: &ZoneProof) -> Result<()> {
    let value = proof.value.as_deref();
    if value.is_some_and(|value| value.len() > 65_535)
        || !smt::verify(
            root.0,
            key.digest()?.0,
            value.map(|value| record_value(value).0),
            &proof.path,
        )
    {
        return Err("invalid leased Zone record proof".into());
    }
    Ok(())
}

/// Prove a lookup from an indexer's externally replayed name heads.
/// A verifier supplies its own authenticated checkpoint to `verify`.
pub fn prove_snapshot(
    namespace: Id,
    block: Id,
    height: u32,
    entries: &[Entry],
    label: &str,
    query: Option<&RecordKey>,
    records: Option<&[Record]>,
) -> Result<Proof> {
    let mut heads = BTreeMap::new();
    let mut outpoints = BTreeSet::new();
    for entry in entries {
        let label = entry
            .output
            .label()
            .ok_or("snapshot entry must be a name state")?;
        if !is_label(label) {
            return Err("invalid canonical snapshot label".into());
        }
        if heads.insert(label, entry).is_some() {
            return Err("duplicate snapshot label".into());
        }
        if entry.outpoint.txid.0 == [0; 32] && entry.outpoint.vout == u32::MAX {
            return Err("snapshot entry has a null outpoint".into());
        }
        if !outpoints.insert(entry.outpoint) {
            return Err("duplicate snapshot outpoint".into());
        }
        if entry.output.amount() == 0 || entry.output.amount() > MAX_MONEY {
            return Err("snapshot entry amount out of range".into());
        }
        if let Output::Lease {
            owner,
            generation,
            expiry,
            ..
        } = &entry.output
        {
            public_key(owner)?;
            if *generation == 0 || *expiry == 0 {
                return Err("snapshot lease must have a positive generation and expiry".into());
            }
        }
    }
    let leaves = heads
        .iter()
        .map(|(&label, &entry)| (name_digest(label).0, state_value(entry).0))
        .collect();
    let checkpoint = checkpoint_for(namespace, block, height, &leaves);
    prove_at(
        checkpoint,
        &leaves,
        heads.get(label).map(|&entry| entry.clone()),
        label,
        query,
        records,
    )
}

fn checkpoint_for(
    namespace: Id,
    block: Id,
    height: u32,
    leaves: &BTreeMap<smt::Digest, smt::Digest>,
) -> Checkpoint {
    Checkpoint {
        namespace,
        block,
        height,
        state_root: Id(smt::root(leaves)),
    }
}

impl Ledger {
    fn leaves(&self) -> BTreeMap<smt::Digest, smt::Digest> {
        self.heads
            .keys()
            .map(|label| {
                let entry = self.entry(label).expect("name head has state");
                (name_digest(label).0, state_value(&entry).0)
            })
            .collect()
    }

    pub fn checkpoint(&self) -> Checkpoint {
        checkpoint_for(self.namespace, self.block, self.height, &self.leaves())
    }

    pub fn prove(
        &self,
        label: &str,
        query: Option<&RecordKey>,
        records: Option<&[Record]>,
    ) -> Result<Proof> {
        let leaves = self.leaves();
        let checkpoint = checkpoint_for(self.namespace, self.block, self.height, &leaves);
        prove_at(
            checkpoint,
            &leaves,
            self.entry(label),
            label,
            query,
            records,
        )
    }
}

fn prove_at(
    checkpoint: Checkpoint,
    leaves: &BTreeMap<smt::Digest, smt::Digest>,
    entry: Option<Entry>,
    label: &str,
    query: Option<&RecordKey>,
    records: Option<&[Record]>,
) -> Result<Proof> {
    if !is_label(label) {
        return Err("invalid canonical root label".into());
    }
    let query_digest = query.map(RecordKey::digest).transpose()?;
    let record = match (&entry, query, query_digest) {
        (
            Some(Entry {
                output: Output::Lease { expiry, zone, .. },
                ..
            }),
            Some(key),
            Some(digest),
        ) if checkpoint.height < *expiry => {
            let records = records.ok_or("zone evidence is unavailable")?;
            let leaves = zone_leaves(records)?;
            if smt::root(&leaves) != zone.0 {
                return Err("zone records do not match the current lease".into());
            }
            let value = records
                .iter()
                .find(|record| &record.key == key)
                .map(|record| record.value.clone());
            Some(ZoneProof {
                value,
                path: smt::prove(&leaves, digest.0),
            })
        }
        _ => None,
    };
    Ok(Proof {
        checkpoint,
        name_path: smt::prove(leaves, name_digest(label).0),
        entry,
        record,
    })
}

pub fn verify<'a>(
    checkpoint: Checkpoint,
    label: &str,
    query: Option<&RecordKey>,
    proof: &'a Proof,
) -> Result<Lookup<'a>> {
    if proof.checkpoint != checkpoint || !is_label(label) {
        return Err("proof does not match the selected checkpoint or label".into());
    }
    let query_digest = query.map(RecordKey::digest).transpose()?;
    if !smt::verify(
        checkpoint.state_root.0,
        name_digest(label).0,
        proof.entry.as_ref().map(|entry| state_value(entry).0),
        &proof.name_path,
    ) {
        return Err("invalid name state proof".into());
    }
    let Some(entry) = &proof.entry else {
        return no_record(proof, Lookup::NameAbsent);
    };
    if entry.output.label() != Some(label) {
        return Err("authenticated entry has wrong label".into());
    }
    let Output::Lease { expiry, zone, .. } = &entry.output else {
        return no_record(proof, Lookup::Unallocated);
    };
    if checkpoint.height >= *expiry {
        return no_record(proof, Lookup::Expired { expiry: *expiry });
    }
    let Some(key) = query_digest else {
        return no_record(proof, Lookup::Active { entry });
    };
    let record = proof
        .record
        .as_ref()
        .ok_or("zone evidence is unavailable")?;
    if record
        .value
        .as_ref()
        .is_some_and(|value| value.len() > 65_535)
        || !smt::verify(
            zone.0,
            key.0,
            record.value.as_ref().map(|value| record_value(value).0),
            &record.path,
        )
    {
        return Err("invalid zone record proof".into());
    }
    match record.value.as_deref() {
        Some(value) => Ok(Lookup::Record { entry, value }),
        None => Ok(Lookup::RecordAbsent { entry }),
    }
}

fn no_record<'a>(proof: &Proof, response: Lookup<'a>) -> Result<Lookup<'a>> {
    if proof.record.is_some() {
        return Err("unexpected zone proof for this lookup".into());
    }
    Ok(response)
}
