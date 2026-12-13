//! DNS/1 records beneath the ordinary leased Zone commitment.

use crate::leased_zone::{self, Cut, Head, DELEGATION_KIND};
use crate::proof::{self, Record, RecordKey, ZoneProof};
use crate::smt;
use crate::types::{is_label, Id, Result};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

const DNS_KIND: &str = "YNSDNS";
const OFFLINE_KIND: &str = "YNSOFFLINE";
const MAX_NAME_BYTES: usize = 253;
const MAX_NODES: usize = 4096;
const MAX_RRSETS: usize = 3 * MAX_NODES;

#[derive(Clone, Copy, Debug, Eq, PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "UPPERCASE")]
pub enum Kind {
    A,
    Aaaa,
    Cname,
}

impl Kind {
    fn code(self) -> u16 {
        match self {
            Self::A => 1,
            Self::Aaaa => 28,
            Self::Cname => 5,
        }
    }

    fn slot(self) -> usize {
        match self {
            Self::A => 0,
            Self::Aaaa => 1,
            Self::Cname => 2,
        }
    }
}

#[derive(Clone, Debug, Eq, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Rrset {
    pub kind: Kind,
    pub ttl: u32,
    /// Lowercase hexadecimal DNS wire RDATA, one entry per record.
    pub rdata: Vec<String>,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct NamedRrset {
    pub relative: String,
    pub rrset: Rrset,
}

fn dns_hash(role: &[u8], bytes: &[u8]) -> Id {
    let mut encoded = b"YNSDNS/1/".to_vec();
    encoded.extend_from_slice(role);
    encoded.push(0);
    encoded.extend_from_slice(bytes);
    Id(smt::hash(&encoded))
}

fn label_key(label: &str) -> smt::Digest {
    dns_hash(b"label", label.as_bytes()).0
}

/// Decode an absolute DNS wire name with no compression or case folding.
fn cname_rdata(mut raw: &[u8]) -> bool {
    if raw.is_empty() || raw.len() > 255 {
        return false;
    }
    while let Some((&length, rest)) = raw.split_first() {
        let length = usize::from(length);
        if length == 0 {
            return rest.is_empty();
        }
        let Some(label) = rest.get(..length) else {
            return false;
        };
        if !std::str::from_utf8(label).is_ok_and(is_label) {
            return false;
        }
        raw = &rest[length..];
    }
    false
}

impl Rrset {
    fn wire(&self) -> Result<Vec<u8>> {
        let count = u16::try_from(self.rdata.len()).map_err(|_| "too many RDATA entries")?;
        if count == 0 || (self.kind == Kind::Cname && count != 1) {
            return Err("invalid RRset item count".into());
        }
        let mut encoded = Vec::new();
        encoded.extend(self.kind.code().to_be_bytes());
        encoded.extend(self.ttl.to_be_bytes());
        encoded.extend(count.to_be_bytes());
        let mut previous = None;
        for entry in &self.rdata {
            let length_ok = match self.kind {
                Kind::A => entry.len() == 8,
                Kind::Aaaa => entry.len() == 32,
                Kind::Cname => (2..=510).contains(&entry.len()),
            };
            if !length_ok || previous.is_some_and(|p: &String| p >= entry) {
                return Err("RRset RDATA must be strictly sorted with the expected lengths".into());
            }
            let raw = hex::decode(entry).map_err(|_| "invalid RDATA hexadecimal")?;
            if hex::encode(&raw) != *entry || (self.kind == Kind::Cname && !cname_rdata(&raw)) {
                return Err("invalid canonical RDATA".into());
            }
            encoded.extend((raw.len() as u16).to_be_bytes());
            encoded.extend(raw);
            previous = Some(entry);
        }
        Ok(encoded)
    }

    fn digest(&self) -> Result<Id> {
        Ok(dns_hash(b"rrset", &self.wire()?))
    }
}

fn labels(relative: &str) -> Result<Vec<&str>> {
    if relative == "@" {
        return Ok(Vec::new());
    }
    if relative.len() > MAX_NAME_BYTES || !relative.split('.').all(is_label) {
        return Err("invalid canonical DNS relative name".into());
    }
    Ok(relative.rsplit('.').collect())
}

fn key(relative: &str, kind: &str) -> RecordKey {
    RecordKey {
        relative: relative.into(),
        kind: kind.into(),
    }
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Node {
    child_root: Id,
    slots: [Option<Id>; 3],
}

impl Node {
    fn digest(&self) -> Result<Id> {
        if self.slots[2].is_some() && (self.slots[0].is_some() || self.slots[1].is_some()) {
            return Err("CNAME conflicts with address RRset".into());
        }
        let mut encoded = self.child_root.0.to_vec();
        for slot in self.slots {
            match slot {
                Some(digest) => {
                    encoded.push(1);
                    encoded.extend(digest.0);
                }
                None => encoded.push(0),
            }
        }
        Ok(dns_hash(b"node", &encoded))
    }

    fn verify_rrset(&self, rrset: &Rrset) -> Result<()> {
        if self.slots[rrset.kind.slot()] != Some(rrset.digest()?) {
            return Err("RRset does not match its committed node slot".into());
        }
        Ok(())
    }
}

#[derive(Default)]
struct Trie {
    rrsets: [Option<Rrset>; 3],
    children: BTreeMap<String, Trie>,
}

type Leaves = BTreeMap<smt::Digest, smt::Digest>;

struct Tree {
    node: Node,
    digest: Id,
    rrsets: [Option<Rrset>; 3],
    children: BTreeMap<String, Tree>,
    leaves: Leaves,
}

impl Tree {
    fn build(records: Vec<NamedRrset>) -> Result<Self> {
        if records.len() > MAX_RRSETS {
            return Err("too many DNS RRsets".into());
        }
        let mut trie = Trie::default();
        let mut node_count = 1;
        for NamedRrset {
            relative,
            mut rrset,
        } in records
        {
            rrset.rdata.sort_unstable();
            let mut node = &mut trie;
            for label in labels(&relative)? {
                node = node.children.entry(label.into()).or_insert_with(|| {
                    node_count += 1;
                    Trie::default()
                });
                if node_count > MAX_NODES {
                    return Err("DNS Zone exceeds the node limit".into());
                }
            }
            let slot = &mut node.rrsets[rrset.kind.slot()];
            if slot.is_some() {
                return Err("duplicate DNS RRset".into());
            }
            *slot = Some(rrset);
        }
        Self::commit(trie)
    }

    fn commit(trie: Trie) -> Result<Self> {
        let mut children = BTreeMap::new();
        let mut leaves = BTreeMap::new();
        for (label, child) in trie.children {
            let child = Self::commit(child)?;
            leaves.insert(label_key(&label), child.digest.0);
            children.insert(label, child);
        }
        let mut slots = [None; 3];
        for (slot, rrset) in slots.iter_mut().zip(&trie.rrsets) {
            *slot = rrset.as_ref().map(Rrset::digest).transpose()?;
        }
        let node = Node {
            child_root: Id(smt::root(&leaves)),
            slots,
        };
        Ok(Self {
            digest: node.digest()?,
            node,
            rrsets: trie.rrsets,
            children,
            leaves,
        })
    }

    fn opening(&self, labels: &[&str]) -> (Vec<Step>, Option<&Self>) {
        let mut current = self;
        let mut path = Vec::new();
        for &label in labels {
            let child = current.children.get(label);
            path.push(Step {
                node: child.map(|child| child.node.clone()),
                path: smt::prove(&current.leaves, label_key(label)),
            });
            let Some(child) = child else {
                return (path, None);
            };
            current = child;
        }
        (path, Some(current))
    }

    fn first_rrset(&self) -> Option<&Rrset> {
        self.rrsets.iter().flatten().next()
    }

    fn terminal(&self, kind: Kind, apex: bool) -> Option<Terminal> {
        let rrset = self.rrsets[kind.slot()]
            .as_ref()
            .or(self.rrsets[Kind::Cname.slot()].as_ref())
            .or_else(|| if apex { None } else { self.first_rrset() });
        if let Some(rrset) = rrset {
            return Some(Terminal::Here {
                rrset: rrset.clone(),
            });
        }
        if apex {
            return None;
        }
        // A built non-apex node with no records always has a record-bearing
        // descendant. Choose the first in label order for reproducible proofs.
        let mut labels = Vec::new();
        let mut next = self;
        while let Some((label, child)) = next.children.first_key_value() {
            labels.push(label.as_str());
            if let Some(rrset) = child.first_rrset() {
                let (path, _) = self.opening(&labels);
                let relative = labels.iter().rev().copied().collect::<Vec<_>>().join(".");
                return Some(Terminal::Descendant {
                    relative,
                    path,
                    rrset: rrset.clone(),
                });
            }
            next = child;
        }
        None
    }
}

fn commitment_record(root: Id) -> Record {
    Record {
        key: key("@", DNS_KIND),
        value: format!("1:{}", String::from(root)),
    }
}

pub fn commitment(records: Vec<NamedRrset>) -> Result<Record> {
    Ok(commitment_record(Tree::build(records)?.digest))
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Step {
    node: Option<Node>,
    path: smt::Proof,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
enum Terminal {
    Here {
        rrset: Rrset,
    },
    Descendant {
        relative: String,
        path: Vec<Step>,
        rrset: Rrset,
    },
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct TreeProof {
    apex: Node,
    path: Vec<Step>,
    terminal: Option<Terminal>,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Proof {
    cut: Option<ZoneProof>,
    offline: Option<ZoneProof>,
    commitment: Option<ZoneProof>,
    tree: Option<TreeProof>,
}

#[derive(Debug, Eq, PartialEq, Serialize)]
#[serde(tag = "status", rename_all = "snake_case")]
pub enum Lookup {
    Record { rrset: Rrset },
    Cname { rrset: Rrset },
    Nodata,
    Nxdomain,
    Delegated { cut: Cut },
    Expired,
    Unsupported,
    EvidenceUnavailable,
}

pub fn prove(
    records: &[Record],
    rrsets: Vec<NamedRrset>,
    relative: &str,
    kind: Kind,
) -> Result<Proof> {
    let labels = labels(relative)?;
    let apex = labels.is_empty();
    let leaves = proof::zone_leaves(records)?;
    let open = |key| proof::prove_zone_record(&leaves, records, &key);
    let cut = labels
        .first()
        .map(|label| open(key(label, DELEGATION_KIND)))
        .transpose()?;
    if cut.as_ref().is_some_and(|cut| cut.value.is_some()) {
        return Ok(Proof {
            cut,
            ..Proof::default()
        });
    }
    let offline = open(key("@", OFFLINE_KIND))?;
    if offline.value.is_some() {
        return Ok(Proof {
            cut,
            offline: Some(offline),
            ..Proof::default()
        });
    }
    let commitment = open(key("@", DNS_KIND))?;
    let tree = if let Some(value) = commitment
        .value
        .as_deref()
        .and_then(|value| value.strip_prefix("1:"))
    {
        let root = Id::try_from(value.to_owned())?;
        let tree = Tree::build(rrsets)?;
        if tree.digest != root {
            return Err("DNS records do not match the committed DNS/1 root".into());
        }
        let (path, node) = tree.opening(&labels);
        Some(TreeProof {
            apex: tree.node.clone(),
            path,
            terminal: node.and_then(|node| node.terminal(kind, apex)),
        })
    } else {
        None
    };
    Ok(Proof {
        cut,
        offline: Some(offline),
        commitment: Some(commitment),
        tree,
    })
}

enum Endpoint<'a> {
    Open(&'a Node),
    Missing,
    Incomplete,
}

fn follow<'a>(mut parent: &'a Node, labels: &[&str], path: &'a [Step]) -> Result<Endpoint<'a>> {
    if path.len() > labels.len() {
        return Err("extra DNS path material".into());
    }
    for (index, (&label, step)) in labels.iter().zip(path).enumerate() {
        let child = step.node.as_ref();
        let digest = child.map(Node::digest).transpose()?;
        if !smt::verify(
            parent.child_root.0,
            label_key(label),
            digest.map(|digest| digest.0),
            &step.path,
        ) {
            return Err("invalid DNS node opening".into());
        }
        let Some(child) = child else {
            if index + 1 != path.len() {
                return Err("DNS path continues after proved absence".into());
            }
            return Ok(Endpoint::Missing);
        };
        parent = child;
    }
    if path.len() == labels.len() {
        Ok(Endpoint::Open(parent))
    } else {
        Ok(Endpoint::Incomplete)
    }
}

/// The host must authenticate this head and its authority for the query's Zone
/// under its chosen chain view. The proof provider must not set the head. Each
/// direct-child cut and the policy and DNS commitments are opened here against
/// that same head before any DNS result can be returned.
pub fn verify(authority: &Head, relative: &str, kind: Kind, proof: Proof) -> Result<Lookup> {
    leased_zone::validate_head(authority)?;
    let query = labels(relative)?;
    if authority.height >= authority.expiry_height {
        return Ok(Lookup::Expired);
    }
    let Proof {
        cut,
        offline,
        commitment,
        tree,
    } = proof;
    match (query.first(), cut) {
        (None, None) => {}
        (None, Some(_)) => return Err("apex lookup has unexpected delegation evidence".into()),
        (Some(_), None) => return Ok(Lookup::EvidenceUnavailable),
        (Some(label), Some(cut)) => {
            proof::verify_zone_record(authority.zone_root, &key(label, DELEGATION_KIND), &cut)?;
            if let Some(value) = cut.value {
                let cut = Cut::decode(&value)?;
                if cut.parent_round_id != authority.round_id
                    || offline.is_some()
                    || commitment.is_some()
                    || tree.is_some()
                {
                    return Err("DNS delegation differs from the requested authority or includes parent DNS evidence".into());
                }
                return Ok(Lookup::Delegated { cut });
            }
        }
    }
    let Some(offline) = offline else {
        return Ok(Lookup::EvidenceUnavailable);
    };
    proof::verify_zone_record(authority.zone_root, &key("@", OFFLINE_KIND), &offline)?;
    if offline.value.is_some() {
        if commitment.is_some() || tree.is_some() {
            return Err(
                "on-chain DNS data cannot replace an authenticated signed Zone policy".into(),
            );
        }
        return Ok(Lookup::Unsupported);
    }
    let Some(commitment) = commitment else {
        return Ok(Lookup::EvidenceUnavailable);
    };
    proof::verify_zone_record(authority.zone_root, &key("@", DNS_KIND), &commitment)?;
    let value = commitment.value.as_deref();
    let Some(value) = value.and_then(|value| value.strip_prefix("1:")) else {
        if tree.is_some() {
            return Err("unexpected tree for absent or unsupported DNS commitment".into());
        }
        return Ok(Lookup::Unsupported);
    };
    let root = Id::try_from(value.to_owned())?;
    let Some(TreeProof {
        apex,
        path,
        terminal,
    }) = tree
    else {
        return Ok(Lookup::EvidenceUnavailable);
    };
    if apex.digest()? != root {
        return Err("DNS apex does not match the committed DNS/1 root".into());
    }
    let node = match follow(&apex, &query, &path)? {
        Endpoint::Open(node) => node,
        Endpoint::Incomplete => return Ok(Lookup::EvidenceUnavailable),
        Endpoint::Missing if terminal.is_none() => return Ok(Lookup::Nxdomain),
        Endpoint::Missing => return Err("RRset supplied for absent DNS node".into()),
    };
    let selected = [kind, Kind::Cname]
        .into_iter()
        .find(|kind| node.slots[kind.slot()].is_some());
    match (selected, terminal) {
        (Some(selected), Some(Terminal::Here { rrset })) if rrset.kind == selected => {
            node.verify_rrset(&rrset)?;
            Ok(if selected == kind {
                Lookup::Record { rrset }
            } else {
                Lookup::Cname { rrset }
            })
        }
        (Some(_), None) => Ok(Lookup::EvidenceUnavailable),
        (Some(_), Some(_)) => Err("expected the complete requested or CNAME RRset".into()),
        (None, None) if query.is_empty() => Ok(Lookup::Nodata),
        (None, None) => Ok(Lookup::EvidenceUnavailable),
        (None, Some(Terminal::Here { rrset })) if !query.is_empty() => {
            node.verify_rrset(&rrset)?;
            Ok(Lookup::Nodata)
        }
        (
            None,
            Some(Terminal::Descendant {
                relative: descendant,
                path,
                rrset,
            }),
        ) if !query.is_empty() => {
            let labels = labels(&descendant)?;
            if labels.is_empty() || relative.len() + descendant.len() + 1 > MAX_NAME_BYTES {
                return Err("invalid DNS descendant name".into());
            }
            match follow(node, &labels, &path)? {
                Endpoint::Open(node) => {
                    node.verify_rrset(&rrset)?;
                    Ok(Lookup::Nodata)
                }
                Endpoint::Incomplete => Ok(Lookup::EvidenceUnavailable),
                Endpoint::Missing => {
                    Err("absence does not prove a record-bearing descendant".into())
                }
            }
        }
        (None, Some(_)) => Err("extra apex DNS existence proof".into()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::types::Outpoint;

    fn id(byte: u8) -> Id {
        Id([byte; 32])
    }

    fn head(records: &[Record]) -> Head {
        Head {
            chain: id(1),
            target: id(2),
            height: 50,
            root: Outpoint {
                txid: id(3),
                vout: 0,
            },
            outpoint: Outpoint {
                txid: id(4),
                vout: 0,
            },
            round_id: id(5),
            rules: id(6),
            zone_root: proof::zone_root(records).unwrap(),
            expiry_height: 60,
        }
    }

    #[test]
    fn wire_and_apex_match_the_design_vectors() {
        let a = Rrset {
            kind: Kind::A,
            ttl: 60,
            rdata: vec!["c0000239".into(), "c000023a".into()],
        };
        assert_eq!(
            hex::encode(a.wire().unwrap()),
            "00010000003c00020004c00002390004c000023a"
        );
        assert_eq!(
            String::from(a.digest().unwrap()),
            "6432be80a7a9e9b6450d6336fd30bfa05889eb9f73c65d27bcb95983eb8313a9"
        );
        let rrsets = vec![NamedRrset {
            relative: "api".into(),
            rrset: a,
        }];
        let record = commitment(rrsets.clone()).unwrap();
        assert_eq!(
            record.value,
            "1:9d926f28561fdf47a2c17cfc3e564ff7a65428dba2fbdf0b7b09a525cb4ce516"
        );
        let missing = prove(&[record], rrsets, "missing", Kind::A).unwrap();
        let sibling = &missing.tree.unwrap().path[0].path.siblings[0];
        assert_eq!(sibling.depth, 0);
        assert_eq!(
            hex::encode(sibling.hash),
            "0f58127092c0388faf8fa21c7b1754f8390ec025cff19e8b3dd1167c9b7df91e"
        );
    }

    #[test]
    fn a_committed_empty_leaf_or_opaque_descendant_does_not_prove_existence() {
        let empty = Node {
            child_root: Id(smt::root(&Leaves::new())),
            slots: [None; 3],
        };
        // Neither an empty leaf nor a subtree digest whose descendants have no
        // records can answer NODATA. Build both directly, bypassing the builder.
        let nested = Leaves::from([(label_key("leaf"), empty.digest().unwrap().0)]);
        let opaque = Node {
            child_root: Id(smt::root(&nested)),
            slots: [None; 3],
        };
        for child in [empty, opaque] {
            let leaves = Leaves::from([(label_key("branch"), child.digest().unwrap().0)]);
            let apex = Node {
                child_root: Id(smt::root(&leaves)),
                slots: [None; 3],
            };
            let records = [commitment_record(apex.digest().unwrap())];
            let outer = proof::zone_leaves(&records).unwrap();
            let open = |key| Some(proof::prove_zone_record(&outer, &records, &key).unwrap());
            let proof = Proof {
                cut: open(key("branch", DELEGATION_KIND)),
                offline: open(key("@", OFFLINE_KIND)),
                commitment: open(key("@", DNS_KIND)),
                tree: Some(TreeProof {
                    apex,
                    path: vec![Step {
                        node: Some(child),
                        path: smt::prove(&leaves, label_key("branch")),
                    }],
                    terminal: None,
                }),
            };
            assert_eq!(
                verify(&head(&records), "branch", Kind::A, proof).unwrap(),
                Lookup::EvidenceUnavailable
            );
        }
    }

    #[test]
    fn tree_builder_rejects_conflicting_or_invalid_wire_records() {
        for raw in ["c00c", "0341504900", "03617069", "036170690061", "01610000"] {
            let set = Rrset {
                kind: Kind::Cname,
                ttl: 60,
                rdata: vec![raw.into()],
            };
            assert!(set.digest().is_err(), "accepted {raw}");
        }
        let a = NamedRrset {
            relative: "api".into(),
            rrset: Rrset {
                kind: Kind::A,
                ttl: 60,
                rdata: vec!["c0000239".into()],
            },
        };
        let cname = NamedRrset {
            relative: "api".into(),
            rrset: Rrset {
                kind: Kind::Cname,
                ttl: 60,
                rdata: vec!["0361706903706179026d6f00".into()],
            },
        };
        assert!(commitment(vec![a.clone(), cname]).is_err());
        assert!(commitment(vec![a.clone(), a]).is_err());
        let duplicate = NamedRrset {
            relative: "api".into(),
            rrset: Rrset {
                kind: Kind::Aaaa,
                ttl: 60,
                rdata: vec!["00".repeat(16); 2],
            },
        };
        assert!(commitment(vec![duplicate]).is_err());
    }
}
