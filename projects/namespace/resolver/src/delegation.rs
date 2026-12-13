//! Read-only authority proofs over a caller-authenticated delegation snapshot.
//! Chain ingestion and the rules for creating and changing the snapshot are external.

use crate::{
    proof::{self, Record, RecordKey, ZoneProof},
    smt,
    types::*,
};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

type Leaves = BTreeMap<smt::Digest, smt::Digest>;

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Scope {
    pub chain: Id,
    pub root: Outpoint,
    pub rules: Id,
}

impl Scope {
    pub fn namespace(&self) -> Id {
        commit("yns/delegation/v1/scope", self)
    }
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
pub enum Mode {
    PermanentOpen { policy: Id },
    Lease { expiry: u32 },
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Head {
    pub name: String,
    pub allocation_id: Id,
    pub generation: u64,
    pub owner: String,
    pub outpoint: Outpoint,
    pub satoshis: u64,
    pub mode: Mode,
    pub record_root: Id,
    pub delegation_root: Id,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Edge {
    pub label: String,
    pub parent_allocation_id: Id,
    pub parent_generation: u64,
    pub child_allocation_id: Id,
    pub child_generation: u64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Zone {
    pub head: Head,
    pub records: Option<Vec<Record>>,
    pub delegations: Vec<Edge>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HeadProof {
    pub head: Head,
    pub path: smt::Proof,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EdgeProof {
    pub edge: Option<Edge>,
    pub path: smt::Proof,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Proof {
    pub checkpoint: Checkpoint,
    pub parent: HeadProof,
    pub cut: EdgeProof,
    pub child: Option<HeadProof>,
    pub record: Option<ZoneProof>,
}

#[derive(Debug, Eq, PartialEq, Serialize)]
#[serde(tag = "status", rename_all = "snake_case")]
pub enum Lookup<'a> {
    Record { authority: &'a Head, value: &'a str },
    RecordAbsent { authority: &'a Head },
    Expired { authority: &'a Head, expiry: u32 },
    EvidenceUnavailable,
}

struct Route<'a> {
    parent: &'a str,
    cut_label: &'a str,
    parent_relative: &'a str,
    child_relative: &'a str,
    child: String,
}

impl<'a> Route<'a> {
    fn parse(name: &'a str) -> Result<Self> {
        let labels: Vec<_> = name.split('.').collect();
        if !(2..=3).contains(&labels.len()) || !labels.iter().all(|label| is_label(label)) {
            return Err("expected two or three canonical name labels".into());
        }
        let (parent_relative, parent) = name.rsplit_once('.').expect("two or three labels");
        let (child_relative, cut_label) = parent_relative
            .rsplit_once('.')
            .unwrap_or(("@", parent_relative));
        Ok(Self {
            parent,
            cut_label,
            parent_relative,
            child_relative,
            child: format!("{cut_label}.{parent}"),
        })
    }

    fn record_key(&self, kind: &str, delegated: bool) -> RecordKey {
        RecordKey {
            relative: if delegated {
                self.child_relative
            } else {
                self.parent_relative
            }
            .into(),
            kind: kind.into(),
        }
    }
}

fn head_key(name: &str) -> smt::Digest {
    commit("yns/delegation/v1/name-key", &name).0
}

fn head_value(head: &Head) -> smt::Digest {
    commit("yns/delegation/v1/name-value", head).0
}

fn edge_key(label: &str) -> smt::Digest {
    commit("yns/delegation/v1/edge-key", &label).0
}

fn edge_value(edge: &Edge) -> smt::Digest {
    commit("yns/delegation/v1/edge-value", edge).0
}

fn validate_head(head: &Head) -> Result<()> {
    let valid_mode = match head.mode {
        Mode::PermanentOpen { .. } => is_label(&head.name),
        Mode::Lease { expiry } => {
            expiry > 0
                && head
                    .name
                    .split_once('.')
                    .is_some_and(|(label, parent)| is_label(label) && is_label(parent))
                && head.delegation_root.0 == smt::root(&BTreeMap::new())
        }
    };
    if !valid_mode
        || head.generation == 0
        || head.satoshis == 0
        || head.satoshis > MAX_MONEY
        || (head.outpoint.txid.0 == [0; 32] && head.outpoint.vout == u32::MAX)
    {
        return Err("invalid delegation-profile head".into());
    }
    public_key(&head.owner)?;
    Ok(())
}

fn validate_edge(parent: &Head, edge: &Edge, label: &str) -> Result<()> {
    if !is_label(&edge.label)
        || edge.label != label
        || edge.parent_allocation_id != parent.allocation_id
        || edge.parent_generation != parent.generation
        || edge.child_allocation_id == parent.allocation_id
        || edge.child_generation == 0
    {
        return Err("delegation edge does not match the parent and cut label".into());
    }
    Ok(())
}

fn validate_child(parent: &Head, child: &Head, edge: &Edge, expected_name: &str) -> Result<()> {
    validate_head(child)?;
    if child.name != expected_name
        || child.allocation_id != edge.child_allocation_id
        || child.generation != edge.child_generation
        || !matches!(child.mode, Mode::Lease { .. })
        || child.outpoint == parent.outpoint
    {
        return Err("child head does not match the authenticated delegation edge".into());
    }
    Ok(())
}

fn verify_head(checkpoint: Checkpoint, name: &str, proof: &HeadProof) -> Result<()> {
    validate_head(&proof.head)?;
    if proof.head.name != name
        || !smt::verify(
            checkpoint.state_root.0,
            head_key(name),
            Some(head_value(&proof.head)),
            &proof.path,
        )
    {
        return Err("invalid delegated name head proof".into());
    }
    Ok(())
}

fn edge_leaves(zone: &Zone) -> Result<Leaves> {
    let mut leaves = BTreeMap::new();
    for edge in &zone.delegations {
        validate_edge(&zone.head, edge, &edge.label)?;
        if leaves
            .insert(edge_key(&edge.label), edge_value(edge))
            .is_some()
        {
            return Err("duplicate delegation cut label".into());
        }
    }
    if smt::root(&leaves) != zone.head.delegation_root.0 {
        return Err("delegations do not match the head commitment".into());
    }
    Ok(leaves)
}

fn prove_record(zone: &Zone, key: &RecordKey) -> Result<Option<ZoneProof>> {
    let Some(records) = &zone.records else {
        return Ok(None);
    };
    let digest = key.digest()?;
    let leaves = proof::zone_leaves(records)?;
    if smt::root(&leaves) != zone.head.record_root.0 {
        return Err("records do not match the head commitment".into());
    }
    Ok(Some(ZoneProof {
        value: records
            .iter()
            .find(|row| &row.key == key)
            .map(|row| row.value.clone()),
        path: smt::prove(&leaves, digest.0),
    }))
}

fn prove_head(leaves: &Leaves, zone: &Zone) -> HeadProof {
    HeadProof {
        head: zone.head.clone(),
        path: smt::prove(leaves, head_key(&zone.head.name)),
    }
}

/// Produce proof material from a supplied snapshot for one or two zone levels.
pub fn prove(
    scope: &Scope,
    block: Id,
    height: u32,
    zones: &[Zone],
    name: &str,
    kind: &str,
) -> Result<Proof> {
    let route = Route::parse(name)?;
    // Validate the requested record type even when no child evidence exists.
    route.record_key(kind, false).digest()?;
    let mut by_name = BTreeMap::new();
    let mut allocation_ids = BTreeSet::new();
    let mut outpoints = BTreeSet::new();
    for zone in zones {
        validate_head(&zone.head)?;
        if matches!(zone.head.mode, Mode::Lease { .. }) && !zone.delegations.is_empty() {
            return Err("an ordinary child lease cannot delegate further".into());
        }
        if by_name.insert(zone.head.name.as_str(), zone).is_some()
            || !allocation_ids.insert(zone.head.allocation_id)
            || !outpoints.insert(zone.head.outpoint)
        {
            return Err(
                "duplicate name, allocation identity or outpoint in delegation snapshot".into(),
            );
        }
    }
    let leaves: Leaves = by_name
        .iter()
        .map(|(&name, &zone)| (head_key(name), head_value(&zone.head)))
        .collect();
    let checkpoint = Checkpoint {
        namespace: scope.namespace(),
        block,
        height,
        state_root: Id(smt::root(&leaves)),
    };
    let parent = by_name
        .get(route.parent)
        .ok_or("missing permanent parent zone")?;
    let delegations = edge_leaves(parent)?;
    let edge = parent
        .delegations
        .iter()
        .find(|edge| edge.label == route.cut_label)
        .cloned();
    let (child, record) = match &edge {
        None => (None, prove_record(parent, &route.record_key(kind, false))?),
        Some(edge) => match by_name.get(route.child.as_str()) {
            None => (None, None),
            Some(child) => {
                validate_child(&parent.head, &child.head, edge, &route.child)?;
                let record = match child.head.mode {
                    Mode::Lease { expiry } if height < expiry => {
                        prove_record(child, &route.record_key(kind, true))?
                    }
                    _ => None,
                };
                (Some(prove_head(&leaves, child)), record)
            }
        },
    };
    Ok(Proof {
        checkpoint,
        parent: prove_head(&leaves, parent),
        cut: EdgeProof {
            edge,
            path: smt::prove(&delegations, edge_key(route.cut_label)),
        },
        child,
        record,
    })
}

/// Verify using a separately authenticated checkpoint and fixed namespace scope.
pub fn verify<'a>(
    scope: &Scope,
    checkpoint: Checkpoint,
    name: &str,
    kind: &str,
    proof: &'a Proof,
) -> Result<Lookup<'a>> {
    if checkpoint.namespace != scope.namespace() || proof.checkpoint != checkpoint {
        return Err("delegation proof does not match the selected checkpoint or scope".into());
    }
    let route = Route::parse(name)?;
    let delegated = proof.cut.edge.is_some();
    let key = route.record_key(kind, delegated).digest()?;
    verify_head(checkpoint, route.parent, &proof.parent)?;
    let parent = &proof.parent.head;
    if !smt::verify(
        parent.delegation_root.0,
        edge_key(route.cut_label),
        proof.cut.edge.as_ref().map(edge_value),
        &proof.cut.path,
    ) {
        return Err("invalid delegation cut proof".into());
    }
    let authority = match &proof.cut.edge {
        None => {
            if proof.child.is_some() {
                return Err("unexpected child head without a delegation cut".into());
            }
            parent
        }
        Some(edge) => {
            validate_edge(parent, edge, route.cut_label)?;
            let Some(child) = &proof.child else {
                return Ok(Lookup::EvidenceUnavailable);
            };
            verify_head(checkpoint, &route.child, child)?;
            validate_child(parent, &child.head, edge, &route.child)?;
            if let Mode::Lease { expiry } = child.head.mode {
                if checkpoint.height >= expiry {
                    return Ok(Lookup::Expired {
                        authority: &child.head,
                        expiry,
                    });
                }
            }
            &child.head
        }
    };
    let Some(record) = &proof.record else {
        return Ok(Lookup::EvidenceUnavailable);
    };
    if record
        .value
        .as_ref()
        .is_some_and(|value| value.len() > 65_535)
        || !smt::verify(
            authority.record_root.0,
            key.0,
            record
                .value
                .as_ref()
                .map(|value| proof::record_value(value).0),
            &record.path,
        )
    {
        return Err("invalid authority record proof".into());
    }
    Ok(match record.value.as_deref() {
        Some(value) => Lookup::Record { authority, value },
        None => Lookup::RecordAbsent { authority },
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const MO_OWNER: &str = "0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798";
    const PAY_OWNER: &str = "02c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5";

    fn id(seed: u8) -> Id {
        Id([seed; 32])
    }

    fn outpoint(seed: u8) -> Outpoint {
        Outpoint {
            txid: id(seed),
            vout: 0,
        }
    }

    fn record(relative: &str, value: &str) -> Record {
        Record {
            key: RecordKey {
                relative: relative.into(),
                kind: "KEY".into(),
            },
            value: value.into(),
        }
    }

    fn fixture() -> (Scope, Vec<Zone>) {
        let scope = Scope {
            chain: id(1),
            root: outpoint(2),
            rules: id(3),
        };
        let edge = Edge {
            label: "pay".into(),
            parent_allocation_id: id(4),
            parent_generation: 1,
            child_allocation_id: id(5),
            child_generation: 2,
        };
        let parent_records = vec![record("www", "www-key"), record("api.pay", "shadow-key")];
        let parent = Zone {
            head: Head {
                name: "mo".into(),
                allocation_id: id(4),
                generation: 1,
                owner: MO_OWNER.into(),
                outpoint: outpoint(6),
                satoshis: 546,
                mode: Mode::PermanentOpen { policy: id(7) },
                record_root: proof::zone_root(&parent_records).unwrap(),
                delegation_root: Id(smt::root(&BTreeMap::from([(
                    edge_key("pay"),
                    edge_value(&edge),
                )]))),
            },
            records: Some(parent_records),
            delegations: vec![edge],
        };
        let child_records = vec![record("api", "child-key")];
        let child = Zone {
            head: Head {
                name: "pay.mo".into(),
                allocation_id: id(5),
                generation: 2,
                owner: PAY_OWNER.into(),
                outpoint: outpoint(8),
                satoshis: 546,
                mode: Mode::Lease { expiry: 110 },
                record_root: proof::zone_root(&child_records).unwrap(),
                delegation_root: Id(smt::root(&BTreeMap::new())),
            },
            records: Some(child_records),
            delegations: vec![],
        };
        (scope, vec![parent, child])
    }

    fn checkpoint(scope: &Scope, block: u8, height: u32, zones: &[Zone]) -> Checkpoint {
        let leaves = zones
            .iter()
            .map(|zone| (head_key(&zone.head.name), head_value(&zone.head)))
            .collect();
        Checkpoint {
            namespace: scope.namespace(),
            block: id(block),
            height,
            state_root: Id(smt::root(&leaves)),
        }
    }

    #[test]
    fn direct_and_delegated_lookup_use_different_authorities() {
        let (scope, zones) = fixture();
        let trusted = checkpoint(&scope, 10, 100, &zones);
        for (name, authority, value) in [
            ("www.mo", &zones[0].head, "www-key"),
            ("api.pay.mo", &zones[1].head, "child-key"),
        ] {
            let proof = prove(&scope, trusted.block, trusted.height, &zones, name, "KEY").unwrap();
            assert_eq!(
                verify(&scope, trusted, name, "KEY", &proof).unwrap(),
                Lookup::Record { authority, value },
            );
        }
        let name = "unknown.mo";
        let proof = prove(&scope, trusted.block, trusted.height, &zones, name, "KEY").unwrap();
        assert_eq!(
            verify(&scope, trusted, name, "KEY", &proof).unwrap(),
            Lookup::RecordAbsent {
                authority: &zones[0].head
            },
        );
    }

    #[test]
    fn cut_never_falls_back_when_child_material_is_missing_or_expired() {
        let (scope, mut zones) = fixture();
        let name = "api.pay.mo";
        let trusted = checkpoint(&scope, 10, 109, &zones);
        let proof = prove(&scope, trusted.block, trusted.height, &zones, name, "KEY").unwrap();
        let parent_record = prove_record(&zones[0], &record("api.pay", "").key)
            .unwrap()
            .unwrap();

        let missing = Proof {
            child: None,
            record: Some(parent_record.clone()),
            ..proof.clone()
        };
        assert_eq!(
            verify(&scope, trusted, name, "KEY", &missing).unwrap(),
            Lookup::EvidenceUnavailable
        );
        let missing = Proof {
            record: None,
            ..proof.clone()
        };
        assert_eq!(
            verify(&scope, trusted, name, "KEY", &missing).unwrap(),
            Lookup::EvidenceUnavailable
        );
        let fallback = Proof {
            record: Some(parent_record),
            ..proof
        };
        assert!(verify(&scope, trusted, name, "KEY", &fallback).is_err());
        zones[1].records = None;
        let missing_data =
            prove(&scope, trusted.block, trusted.height, &zones, name, "KEY").unwrap();
        assert_eq!(
            verify(&scope, trusted, name, "KEY", &missing_data).unwrap(),
            Lookup::EvidenceUnavailable
        );

        let expired = checkpoint(&scope, 11, 110, &zones);
        let proof = prove(&scope, expired.block, expired.height, &zones, name, "KEY").unwrap();
        assert_eq!(
            verify(&scope, expired, name, "KEY", &proof).unwrap(),
            Lookup::Expired {
                authority: &zones[1].head,
                expiry: 110
            },
        );
    }

    #[test]
    fn parent_transfer_keeps_existing_child_edge_and_record_at_the_new_checkpoint() {
        let (scope, mut zones) = fixture();
        let name = "api.pay.mo";
        let old_checkpoint = checkpoint(&scope, 10, 100, &zones);
        let old = prove(
            &scope,
            old_checkpoint.block,
            old_checkpoint.height,
            &zones,
            name,
            "KEY",
        )
        .unwrap();

        zones[0].head.owner = PAY_OWNER.into();
        zones[0].head.outpoint = outpoint(11);
        let next_checkpoint = checkpoint(&scope, 11, 101, &zones);
        let next = prove(
            &scope,
            next_checkpoint.block,
            next_checkpoint.height,
            &zones,
            name,
            "KEY",
        )
        .unwrap();
        assert_eq!(
            old.parent.head.allocation_id,
            next.parent.head.allocation_id
        );
        assert_eq!(old.parent.head.generation, next.parent.head.generation);
        assert_eq!(
            old.parent.head.delegation_root,
            next.parent.head.delegation_root
        );
        assert_eq!(
            verify(&scope, next_checkpoint, name, "KEY", &next).unwrap(),
            Lookup::Record {
                authority: &zones[1].head,
                value: "child-key"
            },
        );
        assert!(verify(&scope, next_checkpoint, name, "KEY", &old).is_err());
        let spoof = Proof {
            checkpoint: next_checkpoint,
            ..old
        };
        assert!(verify(&scope, next_checkpoint, name, "KEY", &spoof).is_err());
    }

    #[test]
    fn wrong_generations_fail_even_when_each_snapshot_membership_is_valid() {
        let (scope, mut zones) = fixture();
        let name = "api.pay.mo";
        let trusted = checkpoint(&scope, 10, 101, &zones);
        let original = prove(&scope, trusted.block, trusted.height, &zones, name, "KEY").unwrap();

        for index in 0..=1 {
            zones[index].head.generation += 1;
            let checkpoint = checkpoint(&scope, 11, 101, &zones);
            let leaves = zones
                .iter()
                .map(|zone| (head_key(&zone.head.name), head_value(&zone.head)))
                .collect();
            let proof = Proof {
                checkpoint,
                parent: prove_head(&leaves, &zones[0]),
                child: Some(prove_head(&leaves, &zones[1])),
                ..original.clone()
            };
            assert!(verify(&scope, checkpoint, name, "KEY", &proof)
                .unwrap_err()
                .contains(if index == 0 {
                    "match the parent"
                } else {
                    "match the authenticated delegation"
                },));
            zones[index].head.generation -= 1;
        }
    }

    #[test]
    fn forged_parent_or_removed_cut_cannot_pass_an_authenticated_checkpoint() {
        let (scope, zones) = fixture();
        let name = "api.pay.mo";
        let trusted = checkpoint(&scope, 10, 100, &zones);
        let original = prove(&scope, trusted.block, trusted.height, &zones, name, "KEY").unwrap();
        let mut spoof = original.clone();
        spoof.parent.head.outpoint = outpoint(11);
        assert!(verify(&scope, trusted, name, "KEY", &spoof).is_err());

        let mut spoof = original.clone();
        spoof.cut.edge = None;
        spoof.child = None;
        spoof.record = prove_record(&zones[0], &record("api.pay", "").key).unwrap();
        assert!(verify(&scope, trusted, name, "KEY", &spoof).is_err());

        let alternate = checkpoint(&scope, 11, 100, &zones);
        assert!(verify(&scope, alternate, name, "KEY", &original).is_err());
        let wrong_scope = Scope {
            rules: id(12),
            ..scope
        };
        assert!(verify(&wrong_scope, trusted, name, "KEY", &original).is_err());
    }

    #[test]
    fn ordinary_root_lease_cannot_create_a_delegation() {
        let (scope, mut zones) = fixture();
        zones[0].head.mode = Mode::Lease { expiry: 105 };
        assert!(prove(&scope, id(10), 100, &zones, "api.pay.mo", "KEY").is_err());
    }
}
