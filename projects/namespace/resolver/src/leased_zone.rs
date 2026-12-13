//! Stateless Zone lookup for ordinary parent and child leases. The caller authenticates
//! each supplied head, including the parent root associated with the queried name.

use crate::{
    proof::{prove_zone_record, verify_zone_record, zone_leaves, Record, RecordKey, ZoneProof},
    types::{is_label, Id, Outpoint, Result},
};
use serde::{Deserialize, Serialize};

pub const DELEGATION_KIND: &str = "YNSDELEGATION";

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Head {
    pub chain: Id,
    pub target: Id,
    pub height: u32,
    pub root: Outpoint,
    pub outpoint: Outpoint,
    pub round_id: Id,
    pub rules: Id,
    pub zone_root: Id,
    pub expiry_height: u32,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Cut {
    pub parent_round_id: Id,
    pub child_root: Outpoint,
    pub child_round_id: Id,
    pub child_rules: Id,
}

impl Cut {
    pub(crate) fn decode(value: &str) -> Result<Self> {
        let cut: Self =
            serde_json::from_str(value).map_err(|_| "invalid leased delegation value")?;
        let encoded = serde_json::to_string(&cut).map_err(|_| "cannot encode leased delegation")?;
        if encoded != value || null_outpoint(cut.child_root) {
            return Err("invalid canonical leased delegation value".into());
        }
        Ok(cut)
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Proof {
    pub cut: ZoneProof,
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
    parent_relative: &'a str,
    cut_label: &'a str,
    child_relative: &'a str,
}

impl<'a> Route<'a> {
    fn parse(name: &'a str, kind: &str) -> Result<Self> {
        if kind == DELEGATION_KIND {
            return Err("the reserved delegation kind cannot be queried as a record".into());
        }
        let invalid_name = "expected two or three canonical name labels";
        let (parent_relative, parent) = name.rsplit_once('.').ok_or(invalid_name)?;
        let (child_relative, cut_label) = match parent_relative.rsplit_once('.') {
            Some((relative, label)) if is_label(relative) => (relative, label),
            Some(_) => return Err(invalid_name.into()),
            None => ("@", parent_relative),
        };
        if !is_label(parent) || !is_label(cut_label) {
            return Err(invalid_name.into());
        }
        let route = Self {
            parent_relative,
            cut_label,
            child_relative,
        };
        route.record_key(kind, false).digest()?;
        Ok(route)
    }

    fn cut_key(&self) -> RecordKey {
        RecordKey {
            relative: self.cut_label.into(),
            kind: DELEGATION_KIND.into(),
        }
    }

    fn record_key(&self, kind: &str, delegated: bool) -> RecordKey {
        let relative = if delegated {
            self.child_relative
        } else {
            self.parent_relative
        };
        RecordKey {
            relative: relative.into(),
            kind: kind.into(),
        }
    }
}

fn null_outpoint(outpoint: Outpoint) -> bool {
    outpoint.txid.0 == [0; 32] && outpoint.vout == u32::MAX
}

pub(crate) fn validate_head(head: &Head) -> Result<()> {
    if null_outpoint(head.root) || null_outpoint(head.outpoint) || head.expiry_height == 0 {
        return Err("invalid leased Zone head".into());
    }
    Ok(())
}

/// Produce the cut proof even when the delegated Zone is unavailable.
pub fn prove(
    parent_records: &[Record],
    child_records: Option<&[Record]>,
    name: &str,
    kind: &str,
) -> Result<Proof> {
    let route = Route::parse(name, kind)?;
    let parent = zone_leaves(parent_records)?;
    let cut = prove_zone_record(&parent, parent_records, &route.cut_key())?;
    let record = if let Some(value) = cut.value.as_deref() {
        Cut::decode(value)?;
        child_records
            .map(|records| {
                prove_zone_record(
                    &zone_leaves(records)?,
                    records,
                    &route.record_key(kind, true),
                )
            })
            .transpose()?
    } else {
        Some(prove_zone_record(
            &parent,
            parent_records,
            &route.record_key(kind, false),
        )?)
    };
    Ok(Proof { cut, record })
}

/// Verify against heads independently authenticated for the same selected chain view.
pub fn verify<'a>(
    parent: &'a Head,
    child: Option<&'a Head>,
    name: &str,
    kind: &str,
    proof: &'a Proof,
) -> Result<Lookup<'a>> {
    let route = Route::parse(name, kind)?;
    validate_head(parent)?;
    verify_zone_record(parent.zone_root, &route.cut_key(), &proof.cut)?;
    let cut = proof.cut.value.as_deref().map(Cut::decode).transpose()?;
    if cut
        .as_ref()
        .is_some_and(|cut| cut.parent_round_id != parent.round_id)
    {
        return Err("leased delegation does not match the authenticated parent round".into());
    }
    if let (Some(cut), Some(child)) = (&cut, child) {
        validate_head(child)?;
        if child.chain != parent.chain
            || child.target != parent.target
            || child.height != parent.height
        {
            return Err("leased child and parent do not share the authenticated chain view".into());
        }
        if child.root != cut.child_root
            || child.round_id != cut.child_round_id
            || child.rules != cut.child_rules
            || child.outpoint == parent.outpoint
        {
            return Err("authenticated child does not match the leased delegation".into());
        }
    }
    if parent.height >= parent.expiry_height {
        return Ok(Lookup::Expired {
            authority: parent,
            expiry: parent.expiry_height,
        });
    }
    let authority = if cut.is_some() {
        let Some(child) = child else {
            return Ok(Lookup::EvidenceUnavailable);
        };
        if child.height >= child.expiry_height {
            return Ok(Lookup::Expired {
                authority: child,
                expiry: child.expiry_height,
            });
        }
        child
    } else {
        parent
    };
    let Some(record) = &proof.record else {
        return Ok(Lookup::EvidenceUnavailable);
    };
    verify_zone_record(
        authority.zone_root,
        &route.record_key(kind, cut.is_some()),
        record,
    )?;
    Ok(match record.value.as_deref() {
        Some(value) => Lookup::Record { authority, value },
        None => Lookup::RecordAbsent { authority },
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::proof::zone_root;

    fn id(value: u8) -> Id {
        Id([value; 32])
    }

    fn outpoint(value: u8) -> Outpoint {
        Outpoint {
            txid: id(value),
            vout: 0,
        }
    }

    fn record(relative: &str, kind: &str, value: &str) -> Record {
        Record {
            key: RecordKey {
                relative: relative.into(),
                kind: kind.into(),
            },
            value: value.into(),
        }
    }

    fn head(value: u8, records: &[Record]) -> Head {
        Head {
            chain: id(1),
            target: id(2),
            height: 100,
            root: outpoint(value),
            outpoint: outpoint(value + 1),
            round_id: id(value + 2),
            rules: id(value + 3),
            zone_root: zone_root(records).unwrap(),
            expiry_height: 150,
        }
    }

    fn fixture() -> (Head, Head, Vec<Record>, Vec<Record>) {
        let child_records = vec![
            record("api", "KEY", "child-key"),
            record("@", "KEY", "apex-key"),
        ];
        let child = head(30, &child_records);
        let mut parent_records = vec![
            record("www", "KEY", "parent-key"),
            record("api.pay", "KEY", "shadow-key"),
        ];
        let cut = Cut {
            parent_round_id: id(12),
            child_root: child.root,
            child_round_id: child.round_id,
            child_rules: child.rules,
        };
        parent_records.push(record(
            "pay",
            DELEGATION_KIND,
            &serde_json::to_string(&cut).unwrap(),
        ));
        let parent = head(10, &parent_records);
        (parent, child, parent_records, child_records)
    }

    #[test]
    fn authenticates_parent_records_and_delegated_relative_names() {
        let (parent, child, parent_records, child_records) = fixture();
        for (name, authority, value) in [
            ("www.mo", &parent, "parent-key"),
            ("pay.mo", &child, "apex-key"),
            ("api.pay.mo", &child, "child-key"),
        ] {
            let proof = prove(&parent_records, Some(&child_records), name, "KEY").unwrap();
            assert_eq!(
                verify(&parent, Some(&child), name, "KEY", &proof).unwrap(),
                Lookup::Record { authority, value }
            );
        }
        let absent = prove(
            &parent_records,
            Some(&child_records),
            "missing.pay.mo",
            "KEY",
        )
        .unwrap();
        assert_eq!(
            verify(&parent, Some(&child), "missing.pay.mo", "KEY", &absent).unwrap(),
            Lookup::RecordAbsent { authority: &child }
        );
        let unavailable = prove(&parent_records, None, "api.pay.mo", "KEY").unwrap();
        assert_eq!(
            verify(&parent, Some(&child), "api.pay.mo", "KEY", &unavailable).unwrap(),
            Lookup::EvidenceUnavailable
        );
    }

    #[test]
    fn prevents_fallback_and_requires_the_exact_child_and_view() {
        let (mut parent, child, parent_records, child_records) = fixture();
        let name = "api.pay.mo";
        let actual = prove(&parent_records, Some(&child_records), name, "KEY").unwrap();
        assert_eq!(
            verify(&parent, None, name, "KEY", &actual).unwrap(),
            Lookup::EvidenceUnavailable
        );
        for wrong in [
            Head {
                chain: id(3),
                ..child.clone()
            },
            Head {
                target: id(3),
                ..child.clone()
            },
            Head {
                height: 101,
                ..child.clone()
            },
            Head {
                root: outpoint(40),
                ..child.clone()
            },
            Head {
                round_id: id(41),
                ..child.clone()
            },
            Head {
                rules: id(42),
                ..child.clone()
            },
            Head {
                outpoint: parent.outpoint,
                ..child.clone()
            },
        ] {
            assert!(verify(&parent, Some(&wrong), name, "KEY", &actual).is_err());
        }
        let missing_cut = prove(&parent_records[..2], None, name, "KEY").unwrap();
        assert!(verify(&parent, Some(&child), name, "KEY", &missing_cut).is_err());
        let shadow = Proof {
            record: missing_cut.record,
            ..actual.clone()
        };
        assert!(verify(&parent, Some(&child), name, "KEY", &shadow).is_err());
        parent.round_id = id(50);
        assert!(verify(&parent, Some(&child), name, "KEY", &actual).is_err());
    }

    #[test]
    fn rejects_malformed_committed_cuts_and_reserved_queries() {
        let (mut parent, child, mut parent_records, child_records) = fixture();
        let name = "api.pay.mo";
        let actual = prove(&parent_records, Some(&child_records), name, "KEY").unwrap();
        assert!(prove(&parent_records, None, name, DELEGATION_KIND).is_err());
        assert!(verify(&parent, Some(&child), name, DELEGATION_KIND, &actual).is_err());
        for name in ["mo", "a.b.pay.mo", "api.Pay.mo", "@.pay.mo", "api..mo"] {
            assert!(prove(&parent_records, Some(&child_records), name, "KEY").is_err());
        }
        let canonical = parent_records[2].value.clone();
        let reordered =
            serde_json::to_string(&serde_json::from_str::<serde_json::Value>(&canonical).unwrap())
                .unwrap();
        for malformed in [String::new(), format!(" {canonical}"), reordered] {
            parent_records[2].value = malformed;
            parent.zone_root = zone_root(&parent_records).unwrap();
            assert!(prove(&parent_records, Some(&child_records), name, "KEY").is_err());
            let route = Route::parse(name, "KEY").unwrap();
            let cut = prove_zone_record(
                &zone_leaves(&parent_records).unwrap(),
                &parent_records,
                &route.cut_key(),
            )
            .unwrap();
            let proof = Proof { cut, record: None };
            assert!(verify(&parent, Some(&child), name, "KEY", &proof).is_err());
        }
    }

    #[test]
    fn expiry_of_either_lease_ends_the_route() {
        let (mut parent, mut child, parent_records, child_records) = fixture();
        let name = "api.pay.mo";
        let proof = prove(&parent_records, Some(&child_records), name, "KEY").unwrap();
        child.expiry_height = 100;
        assert_eq!(
            verify(&parent, Some(&child), name, "KEY", &proof).unwrap(),
            Lookup::Expired {
                authority: &child,
                expiry: 100
            }
        );
        parent.expiry_height = 100;
        assert_eq!(
            verify(&parent, Some(&child), name, "KEY", &proof).unwrap(),
            Lookup::Expired {
                authority: &parent,
                expiry: 100
            }
        );
    }
}
