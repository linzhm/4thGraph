//! Shared spend evidence over a caller-authenticated range of native-valid BSV blocks.

use crate::smt::{self, Digest};
use crate::types::{Id, Outpoint, Result};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[cfg(not(any(target_arch = "wasm32", target_os = "zkvm")))]
pub mod persistent;

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Coverage {
    pub chain: Id,
    pub anchor: Id,
    pub anchor_height: u32,
    pub target: Id,
    pub target_height: u32,
}

impl Coverage {
    fn check(self) -> Result<()> {
        if self.target_height < self.anchor_height
            || (self.anchor_height == self.target_height) != (self.anchor == self.target)
        {
            return Err("invalid spend coverage endpoints".into());
        }
        Ok(())
    }

    fn includes(self, point: Point) -> bool {
        self.anchor_height < point.height && point.height <= self.target_height
    }

    fn check_next(self, previous: Option<Point>, next: Point) -> Result<()> {
        if !self.includes(next) || previous.is_some_and(|old| old > next) {
            return Err("spend observations must be in coverage and in chain order".into());
        }
        Ok(())
    }
}

#[derive(Clone, Copy, Debug, Eq, Ord, PartialEq, PartialOrd, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Point {
    pub height: u32,
    pub transaction_index: u32,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Spend {
    pub outpoint: Outpoint,
    pub at: Point,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Checkpoint {
    pub coverage: Coverage,
    pub root: Id,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Query {
    pub outpoint: Outpoint,
    pub created: Point,
}

#[derive(Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Proof {
    pub last_spend: Option<Point>,
    pub path: smt::Proof,
}

#[derive(Debug, Serialize)]
pub struct Bundle {
    pub checkpoint: Checkpoint,
    /// Proofs follow the input outpoint order.
    pub proofs: Vec<Proof>,
}

/// A portable list of last spends in ascending SMT key order.
#[cfg(not(target_arch = "wasm32"))]
#[derive(Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Snapshot {
    pub checkpoint: Checkpoint,
    pub entries: Vec<Spend>,
}

#[cfg(not(target_arch = "wasm32"))]
#[derive(Debug, Serialize)]
pub struct SnapshotUpdate {
    pub snapshot: Snapshot,
    /// When requested, one prior-root opening per new input in input order.
    pub witnesses: Vec<Proof>,
    /// Final-root openings in requested outpoint order.
    pub proofs: Vec<Proof>,
}

#[cfg(not(target_arch = "wasm32"))]
#[derive(Default)]
struct SnapshotState {
    tree: smt::WitnessTree,
    entries: BTreeMap<Digest, Spend>,
}

#[derive(Debug, Eq, PartialEq, Serialize)]
#[serde(tag = "status", rename_all = "snake_case")]
pub enum Observation {
    Unspent,
    Spent { at: Point },
}

fn key(outpoint: Outpoint) -> Result<Digest> {
    key_with(smt::hash, outpoint)
}

fn key_with(digest: smt::HashFn, outpoint: Outpoint) -> Result<Digest> {
    if outpoint.txid == Id([0; 32]) && outpoint.vout == u32::MAX {
        return Err("coinbase null outpoint has no spend record".into());
    }
    const DOMAIN: &[u8] = b"yns/spent-outpoint/v1\0";
    let mut preimage = [0; DOMAIN.len() + 36];
    preimage[..DOMAIN.len()].copy_from_slice(DOMAIN);
    preimage[DOMAIN.len()..DOMAIN.len() + 32].copy_from_slice(&outpoint.txid.0);
    preimage[DOMAIN.len() + 32..].copy_from_slice(&outpoint.vout.to_le_bytes());
    Ok(digest(&preimage))
}

fn value(point: Point) -> Digest {
    value_with(smt::hash, point)
}

fn value_with(digest: smt::HashFn, point: Point) -> Digest {
    const DOMAIN: &[u8] = b"yns/spend-position/v1\0";
    let mut preimage = [0; DOMAIN.len() + 8];
    preimage[..DOMAIN.len()].copy_from_slice(DOMAIN);
    preimage[DOMAIN.len()..DOMAIN.len() + 4].copy_from_slice(&point.height.to_le_bytes());
    preimage[DOMAIN.len() + 4..].copy_from_slice(&point.transaction_index.to_le_bytes());
    digest(&preimage)
}

pub fn empty_root() -> Id {
    Id(smt::empty_root())
}

/// Extend the authenticated spend root for one input found by the block parser.
/// Another spend of this outpoint can replace its earlier position.
pub fn update(root: Id, spend: Spend, previous: Option<Point>, path: &smt::Proof) -> Result<Id> {
    update_with(smt::Hashing::native(), root, spend, previous, path)
}

/// Reuse cached empty hashes when verifying a batch with an accelerated SHA-256.
pub struct SpendHasher(smt::Hashing);

impl SpendHasher {
    /// The supplied function must produce the same bytes as standard SHA-256.
    pub fn new(hash: fn(&[u8]) -> Digest) -> Self {
        Self(smt::Hashing::new(hash))
    }

    pub fn empty_root(&self) -> Id {
        Id(self.0.empty_root())
    }

    pub fn update(
        &self,
        root: Id,
        spend: Spend,
        previous: Option<Point>,
        path: &smt::Proof,
    ) -> Result<Id> {
        update_with(&self.0, root, spend, previous, path)
    }

    /// Authenticate a spend observation using this batch's supplied hash implementation.
    pub fn verify(&self, checkpoint: Checkpoint, query: Query, proof: &Proof) -> Result<Observation> {
        verify_with(&self.0, checkpoint, query, proof)
    }
}

fn update_with(
    hashing: &smt::Hashing,
    root: Id,
    spend: Spend,
    previous: Option<Point>,
    path: &smt::Proof,
) -> Result<Id> {
    if previous.is_some_and(|at| at >= spend.at) {
        return Err("prior spend must precede the new spend".into());
    }
    hashing
        .replace(
            root.0,
            key_with(hashing.digest, spend.outpoint)?,
            previous.map(|at| value_with(hashing.digest, at)),
            value_with(hashing.digest, spend.at),
            path,
        )
        .map(Id)
        .ok_or_else(|| "spend update proof does not match the prior root".into())
}

/// Produce one ordered prior-root opening per input, starting from the empty tree.
/// Callers can split this sequence at block boundaries for recursive proofs.
pub fn prepare_witnesses(coverage: Coverage, spends: &[Spend]) -> Result<Bundle> {
    coverage.check()?;
    let mut tree = smt::WitnessTree::default();
    let mut positions = BTreeMap::new();
    let mut proofs = Vec::with_capacity(spends.len());
    let mut previous = None;
    for &Spend { outpoint, at } in spends {
        coverage.check_next(previous, at)?;
        let key = key(outpoint)?;
        let last_spend = positions.insert(key, at);
        if last_spend == Some(at) {
            return Err("duplicate spend in a transaction".into());
        }
        proofs.push(Proof {
            last_spend,
            path: tree.insert(key, value(at)),
        });
        previous = Some(at);
    }
    Ok(Bundle {
        checkpoint: Checkpoint {
            coverage,
            root: Id(tree.root()),
        },
        proofs,
    })
}

/// The host supplies every real input from already checked blocks in the coverage range.
pub fn prove(coverage: Coverage, spends: &[Spend], outpoints: &[Outpoint]) -> Result<Bundle> {
    coverage.check()?;
    let mut positions = BTreeMap::new();
    let mut previous = None;
    for &Spend { outpoint, at } in spends {
        coverage.check_next(previous, at)?;
        if positions.insert(key(outpoint)?, at) == Some(at) {
            return Err("duplicate spend in a transaction".into());
        }
        previous = Some(at);
    }
    let leaves = positions
        .iter()
        .map(|(&key, &at)| (key, value(at)))
        .collect();
    let keys = outpoints
        .iter()
        .copied()
        .map(key)
        .collect::<Result<Vec<_>>>()?;
    let (root, paths) = smt::root_and_prove(&leaves, &keys);
    Ok(Bundle {
        checkpoint: Checkpoint {
            coverage,
            root: Id(root),
        },
        proofs: keys
            .into_iter()
            .zip(paths)
            .map(|(key, path)| Proof {
                last_spend: positions.get(&key).copied(),
                path,
            })
            .collect(),
    })
}

/// Build a reusable state from the full first range of checked blocks.
#[cfg(not(target_arch = "wasm32"))]
pub fn build_snapshot(
    coverage: Coverage,
    spends: &[Spend],
    outpoints: &[Outpoint],
    include_witnesses: bool,
) -> Result<SnapshotUpdate> {
    coverage.check()?;
    SnapshotState::default().advance(coverage, coverage, spends, outpoints, include_witnesses)
}

/// The caller independently authenticates `previous` and checks all extension blocks.
/// Restoring verifies retained leaves against that checkpoint before any updates.
#[cfg(not(target_arch = "wasm32"))]
pub fn extend_snapshot(
    previous: Checkpoint,
    snapshot: &Snapshot,
    extension: Coverage,
    spends: &[Spend],
    outpoints: &[Outpoint],
    include_witnesses: bool,
) -> Result<SnapshotUpdate> {
    extension.check()?;
    let old = previous.coverage;
    if extension.chain != old.chain
        || extension.anchor != old.target
        || extension.anchor_height != old.target_height
        || extension.target_height <= extension.anchor_height
    {
        return Err("spend snapshot extension must advance the exact prior checkpoint".into());
    }
    let coverage = Coverage {
        target: extension.target,
        target_height: extension.target_height,
        ..old
    };
    coverage.check()?;
    SnapshotState::restore(previous, snapshot)?.advance(
        coverage,
        extension,
        spends,
        outpoints,
        include_witnesses,
    )
}

#[cfg(not(target_arch = "wasm32"))]
impl SnapshotState {
    fn restore(previous: Checkpoint, snapshot: &Snapshot) -> Result<Self> {
        previous.coverage.check()?;
        if previous != snapshot.checkpoint {
            return Err("spend snapshot differs from the authenticated checkpoint".into());
        }
        let mut state = Self::default();
        let mut prior_key = None;
        for &entry in &snapshot.entries {
            let key = key(entry.outpoint)?;
            if !previous.coverage.includes(entry.at) || prior_key.is_some_and(|prior| prior >= key)
            {
                return Err(
                    "spend snapshot entries must be unique, ordered and inside coverage".into(),
                );
            }
            state.tree.set(key, value(entry.at));
            state.entries.insert(key, entry);
            prior_key = Some(key);
        }
        if previous.root != Id(state.tree.root()) {
            return Err("spend snapshot leaves do not match the authenticated root".into());
        }
        Ok(state)
    }

    fn advance(
        mut self,
        coverage: Coverage,
        extension: Coverage,
        spends: &[Spend],
        outpoints: &[Outpoint],
        include_witnesses: bool,
    ) -> Result<SnapshotUpdate> {
        let mut previous = None;
        let mut witnesses = if include_witnesses {
            Vec::with_capacity(spends.len())
        } else {
            Vec::new()
        };
        for &spend in spends {
            extension.check_next(previous, spend.at)?;
            let key = key(spend.outpoint)?;
            let last_spend = self.entries.insert(key, spend).map(|old| old.at);
            if last_spend == Some(spend.at) {
                return Err("duplicate spend in a transaction".into());
            }
            if include_witnesses {
                witnesses.push(Proof {
                    last_spend,
                    path: self.tree.insert(key, value(spend.at)),
                });
            } else {
                self.tree.set(key, value(spend.at));
            }
            previous = Some(spend.at);
        }
        let proofs = outpoints
            .iter()
            .map(|&outpoint| {
                let key = key(outpoint)?;
                Ok(Proof {
                    last_spend: self.entries.get(&key).map(|spend| spend.at),
                    path: self.tree.prove(key),
                })
            })
            .collect::<Result<_>>()?;
        Ok(SnapshotUpdate {
            snapshot: Snapshot {
                checkpoint: Checkpoint {
                    coverage,
                    root: Id(self.tree.root()),
                },
                entries: self.entries.into_values().collect(),
            },
            witnesses,
            proofs,
        })
    }
}

/// The checkpoint and creation point are independent verifier inputs. A provider's
/// proof alone cannot establish a complete checkpoint or prove the output existed.
pub fn verify(checkpoint: Checkpoint, query: Query, proof: &Proof) -> Result<Observation> {
    verify_with(smt::Hashing::native(), checkpoint, query, proof)
}

fn verify_with(
    hashing: &smt::Hashing,
    checkpoint: Checkpoint,
    query: Query,
    proof: &Proof,
) -> Result<Observation> {
    let coverage = checkpoint.coverage;
    coverage.check()?;
    if !coverage.includes(query.created) {
        return Err("output creation falls outside the authenticated spend coverage".into());
    }
    if proof.last_spend.is_some_and(|at| !coverage.includes(at))
        || !hashing.verify(
            checkpoint.root.0,
            key_with(hashing.digest, query.outpoint)?,
            proof.last_spend.map(|at| value_with(hashing.digest, at)),
            &proof.path,
        )
    {
        return Err("spend proof does not match the authenticated checkpoint".into());
    }
    Ok(match proof.last_spend {
        Some(at) if at >= query.created => Observation::Spent { at },
        _ => Observation::Unspent,
    })
}

#[cfg(all(test, not(target_arch = "wasm32")))]
mod snapshots {
    use super::*;
    use serde_json::json;

    fn ranges() -> (Coverage, Coverage) {
        let prefix = Coverage {
            chain: Id([1; 32]),
            anchor: Id([2; 32]),
            anchor_height: 157,
            target: Id([3; 32]),
            target_height: 160,
        };
        let extension = Coverage {
            chain: prefix.chain,
            anchor: prefix.target,
            anchor_height: prefix.target_height,
            target: Id([4; 32]),
            target_height: 162,
        };
        (prefix, extension)
    }

    fn spend(vout: u32, height: u32, transaction_index: u32) -> Spend {
        Spend {
            outpoint: Outpoint {
                txid: Id([8; 32]),
                vout,
            },
            at: Point {
                height,
                transaction_index,
            },
        }
    }

    #[test]
    fn restored_tree_matches_full_replay_and_opens_only_new_inputs() {
        let (prefix, extension) = ranges();
        let initial = [spend(0, 158, 1), spend(4, 159, 2), spend(7, 160, 1)];
        let delta = [spend(0, 161, 1), spend(2, 161, 1), spend(2, 162, 3)];
        let queries = [
            delta[2].outpoint,
            spend(5, 161, 1).outpoint,
            initial[1].outpoint,
        ];
        let whole = [initial, delta].concat();
        let full_coverage = Coverage {
            target: extension.target,
            target_height: extension.target_height,
            ..prefix
        };
        let expected = prove(full_coverage, &whole, &queries).unwrap();
        let witnessed = prepare_witnesses(full_coverage, &whole).unwrap();
        let first = build_snapshot(prefix, &initial, &queries, true).unwrap();
        let previous = prove(prefix, &initial, &[]).unwrap().checkpoint;
        let encoded = serde_json::to_vec(&first.snapshot).unwrap();
        let snapshot: Snapshot = serde_json::from_slice(&encoded).unwrap();
        let mut extended_root = previous.root;
        let next = extend_snapshot(previous, &snapshot, extension, &delta, &queries, true).unwrap();
        assert_eq!(next.witnesses, witnessed.proofs[initial.len()..]);
        for (&new, proof) in delta.iter().zip(&next.witnesses) {
            extended_root = update(extended_root, new, proof.last_spend, &proof.path).unwrap();
        }
        assert_eq!(next.snapshot.checkpoint, expected.checkpoint);
        assert_eq!(next.snapshot.checkpoint.root, extended_root);
        assert_eq!(next.proofs, expected.proofs);
        assert_eq!(next.snapshot.entries.len(), 4);
        assert_eq!(
            next.snapshot
                .entries
                .iter()
                .find(|entry| entry.outpoint == delta[2].outpoint),
            Some(&delta[2])
        );
        let without_witnesses =
            extend_snapshot(previous, &snapshot, extension, &delta, &queries, false).unwrap();
        assert!(without_witnesses.witnesses.is_empty());
        assert_eq!(without_witnesses.snapshot, next.snapshot);
        assert_eq!(without_witnesses.proofs, next.proofs);
    }

    #[test]
    fn restore_rejects_untrusted_metadata_missing_leaves_and_noncanonical_entries() {
        let (prefix, extension) = ranges();
        let old = [spend(0, 158, 1), spend(4, 160, 2)];
        let independent = prove(prefix, &old, &[]).unwrap().checkpoint;
        let mut snapshot = build_snapshot(prefix, &old, &[], false).unwrap().snapshot;
        snapshot.entries.reverse();
        let restore = |snapshot: &Snapshot| {
            extend_snapshot(independent, snapshot, extension, &[], &[], false)
        };
        assert!(restore(&snapshot).unwrap_err().contains("unique, ordered"));
        snapshot.entries.reverse();
        let missing = snapshot.entries.pop().unwrap();
        assert!(restore(&snapshot)
            .unwrap_err()
            .contains("authenticated root"));
        snapshot.entries.push(missing);
        snapshot.entries.push(missing);
        assert!(restore(&snapshot).unwrap_err().contains("unique, ordered"));
        snapshot.entries.pop();
        snapshot.entries[0].at.height = prefix.anchor_height;
        assert!(restore(&snapshot).unwrap_err().contains("inside coverage"));
        // Replacing the claimed root too cannot replace the independently authenticated root.
        snapshot = build_snapshot(prefix, &old[..1], &[], false)
            .unwrap()
            .snapshot;
        assert!(restore(&snapshot)
            .unwrap_err()
            .contains("authenticated checkpoint"));
    }

    #[test]
    fn extension_checks_order_and_the_exact_prior_endpoint() {
        let (prefix, extension) = ranges();
        let snapshot = build_snapshot(prefix, &[spend(0, 160, 1)], &[], false)
            .unwrap()
            .snapshot;
        let previous = snapshot.checkpoint;
        let extend = |coverage, delta: &[Spend]| {
            extend_snapshot(previous, &snapshot, coverage, delta, &[], false)
        };
        for bad in [
            Coverage {
                chain: Id([5; 32]),
                ..extension
            },
            Coverage {
                anchor: Id([5; 32]),
                ..extension
            },
            Coverage {
                anchor_height: 159,
                ..extension
            },
            Coverage {
                target: extension.anchor,
                target_height: extension.anchor_height,
                ..extension
            },
        ] {
            assert!(extend(bad, &[])
                .unwrap_err()
                .contains("exact prior checkpoint"));
        }
        let a = spend(0, 161, 1);
        let b = spend(4, 162, 2);
        assert!(extend(extension, &[b, a]).is_err());
        assert!(extend(extension, &[spend(9, 160, 1)]).is_err());
        assert!(extend(extension, &[spend(9, 163, 1)]).is_err());
        assert!(extend(extension, &[a, a]).is_err());
        let empty = extend(extension, &[]).unwrap();
        assert_eq!(empty.snapshot.checkpoint.root, previous.root);
        assert_eq!(empty.snapshot.checkpoint.coverage.target, extension.target);
    }

    #[test]
    fn native_json_commands_accept_defaults_and_round_trip_a_snapshot() {
        let (prefix, extension) = ranges();
        let build = json!({ "command": "build_spend_snapshot", "coverage": prefix, "spends": [] });
        let first = crate::run(serde_json::from_value(build).unwrap()).unwrap();
        assert_eq!(first["witnesses"], json!([]));
        assert_eq!(first["proofs"], json!([]));
        let new = spend(4, 162, 2);
        let append = json!({
            "command": "extend_spend_snapshot", "snapshot": first["snapshot"],
            "previous": first["snapshot"]["checkpoint"], "extension": extension,
            "spends": [new], "outpoints": [new.outpoint], "include_witnesses": true,
        });
        let next = crate::run(serde_json::from_value(append).unwrap()).unwrap();
        assert_eq!(
            next["snapshot"]["checkpoint"]["coverage"]["anchor_height"],
            157
        );
        assert_eq!(
            next["snapshot"]["checkpoint"]["coverage"]["target_height"],
            162
        );
        assert_eq!(next["witnesses"][0]["last_spend"], json!(null));
        assert_eq!(next["proofs"][0]["last_spend"], json!(new.at));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn spend_updates_bind_prior_position_and_proof_order() {
        let coverage = Coverage {
            chain: Id([1; 32]),
            anchor: Id([2; 32]),
            anchor_height: 9,
            target: Id([3; 32]),
            target_height: 11,
        };
        let mut spend = Spend {
            outpoint: Outpoint {
                txid: Id([4; 32]),
                vout: 3,
            },
            at: Point {
                height: 10,
                transaction_index: 2,
            },
        };
        let first = spend;
        spend.outpoint.vout = 4;
        let second = spend;
        spend = first;
        spend.at.height = 11;
        let spends = [first, second, spend];

        let witnesses = prepare_witnesses(coverage, &spends).unwrap();
        assert_eq!(witnesses.proofs[2].last_spend, Some(first.at));
        let commit_all = prove(coverage, &spends, &[]).unwrap().checkpoint;
        assert_eq!(witnesses.checkpoint, commit_all);

        let mut root = empty_root();
        let hasher = SpendHasher::new(smt::hash);
        let mut alternate_root = hasher.empty_root();
        for (&spend, opening) in spends.iter().zip(&witnesses.proofs) {
            root = update(root, spend, opening.last_spend, &opening.path).unwrap();
            alternate_root = hasher
                .update(alternate_root, spend, opening.last_spend, &opening.path)
                .unwrap();
        }
        assert_eq!(root, commit_all.root);
        assert_eq!(alternate_root, root);

        let last = &witnesses.proofs[2];
        // The earlier leaf is indispensable even when the path is correct.
        let before_last = prove(coverage, &spends[..2], &[]).unwrap().checkpoint.root;
        assert!(update(before_last, spend, None, &last.path).is_err());
        assert!(update(before_last, spend, Some(spend.at), &last.path).is_err());
        assert!(update(
            before_last,
            spend,
            last.last_spend,
            &witnesses.proofs[1].path
        )
        .is_err());
        assert!(prepare_witnesses(coverage, &[spend, second]).is_err());
        assert!(prepare_witnesses(coverage, &[first, first]).is_err());
    }

    #[test]
    fn one_root_checks_multiple_exact_outpoints_and_creation_positions() {
        let coverage = Coverage {
            chain: Id([1; 32]),
            anchor: Id([2; 32]),
            anchor_height: 9,
            target: Id([3; 32]),
            target_height: 11,
        };
        let point = |height, transaction_index| Point {
            height,
            transaction_index,
        };
        let spent = Outpoint {
            txid: Id([4; 32]),
            vout: 3,
        };
        let distinct = Outpoint { vout: 4, ..spent };
        let at = point(10, 2);
        let bundle = prove(
            coverage,
            &[Spend {
                outpoint: spent,
                at,
            }],
            &[spent, distinct],
        )
        .unwrap();
        let query = Query {
            outpoint: spent,
            created: point(10, 1),
        };
        let mut checks = bundle.proofs.into_iter();
        let member = checks.next().unwrap();
        let absent = checks.next().unwrap();
        let checkpoint = bundle.checkpoint;
        assert_eq!(
            verify(checkpoint, query, &member),
            Ok(Observation::Spent { at })
        );
        assert_eq!(
            verify(
                checkpoint,
                Query {
                    created: point(10, 3),
                    ..query
                },
                &member
            ),
            Ok(Observation::Unspent),
        );
        assert_eq!(
            verify(
                checkpoint,
                Query {
                    outpoint: distinct,
                    ..query
                },
                &absent
            ),
            Ok(Observation::Unspent),
        );
        assert!(verify(checkpoint, query, &absent).is_err());
        assert!(verify(
            checkpoint,
            Query {
                created: point(9, 3),
                ..query
            },
            &member
        )
        .is_err());
        let different_view = prove(
            Coverage {
                target: Id([5; 32]),
                ..coverage
            },
            &[],
            &[],
        )
        .unwrap();
        assert!(verify(different_view.checkpoint, query, &member).is_err());
    }
}
