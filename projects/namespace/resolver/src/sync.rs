//! Synchronization for the synthetic reference network. The receiver selects
//! the trusted policy, current checkpoint and target block independently of
//! the service that provides the block bodies.

use crate::{ledger::Ledger, types::*};
use serde::Serialize;

#[derive(Debug, Eq, PartialEq, Serialize)]
pub struct SyncOutcome {
    pub previous: Checkpoint,
    pub common: Checkpoint,
    pub checkpoint: Checkpoint,
    pub discarded_blocks: usize,
    pub applied_blocks: usize,
}

pub struct SyncIndex {
    ledger: Ledger,
    retained: Vec<Block>,
    current: Checkpoint,
}

impl SyncIndex {
    pub fn from_retained(policy: Policy, retained: &[Block], current: Checkpoint) -> Result<Self> {
        let ledger = Ledger::replay(policy, retained, current.block)?;
        if ledger.checkpoint() != current {
            return Err("retained view does not match the authenticated checkpoint".into());
        }
        Ok(Self {
            ledger,
            retained: retained.to_vec(),
            current,
        })
    }

    pub fn ledger(&self) -> &Ledger {
        &self.ledger
    }

    pub fn synchronize(
        &mut self,
        common: Checkpoint,
        delta: &[Block],
        target: Id,
    ) -> Result<SyncOutcome> {
        let common_count = common
            .height
            .checked_sub(self.ledger.policy.anchor_height)
            .and_then(|offset| usize::try_from(offset).ok())
            .filter(|offset| *offset <= self.retained.len())
            .ok_or("common checkpoint is outside retained history")?;
        if common.namespace != self.current.namespace {
            return Err("common checkpoint belongs to another namespace".into());
        }

        let discarded_blocks = self.retained.len() - common_count;
        let candidate = if discarded_blocks == 0 {
            if common != self.current {
                return Err("common checkpoint does not match the retained tip".into());
            }
            self.ledger.clone()
        } else {
            let known = Ledger::replay(
                self.ledger.policy.clone(),
                &self.retained[..common_count],
                common.block,
            )?;
            if known.checkpoint() != common {
                return Err("common checkpoint does not match retained history".into());
            }
            known
        };

        // Stage all new effects, including the final target check, before
        // discarding the old suffix or making a new checkpoint visible.
        let candidate = candidate.advance(delta, target)?;
        let checkpoint = if delta.is_empty() {
            common
        } else {
            candidate.checkpoint()
        };
        let outcome = SyncOutcome {
            previous: self.current,
            common,
            checkpoint,
            discarded_blocks,
            applied_blocks: delta.len(),
        };
        self.retained.truncate(common_count);
        self.retained.extend_from_slice(delta);
        self.ledger = candidate;
        self.current = checkpoint;
        Ok(outcome)
    }
}

pub fn synchronize(
    policy: Policy,
    retained: &[Block],
    current: Checkpoint,
    common: Checkpoint,
    delta: &[Block],
    target: Id,
) -> Result<SyncOutcome> {
    SyncIndex::from_retained(policy, retained, current)?.synchronize(common, delta, target)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{demo, proof, Request};

    struct Fixture {
        policy: Policy,
        blocks: Vec<Block>,
        target: Id,
    }

    impl Fixture {
        fn new() -> Self {
            let Request::Prove {
                policy,
                blocks,
                target,
                ..
            } = demo::example().unwrap()
            else {
                panic!("the reference example must be a proof request")
            };
            Self {
                policy,
                blocks,
                target,
            }
        }

        fn checkpoint(&self, count: usize) -> Checkpoint {
            let target = self.blocks[..count]
                .last()
                .map(|block| block.id(self.policy.root()))
                .unwrap_or(self.policy.anchor);
            Ledger::replay(self.policy.clone(), &self.blocks[..count], target)
                .unwrap()
                .checkpoint()
        }

        fn index(&self, count: usize) -> SyncIndex {
            SyncIndex::from_retained(
                self.policy.clone(),
                &self.blocks[..count],
                self.checkpoint(count),
            )
            .unwrap()
        }
    }

    #[test]
    fn warm_extension_matches_independent_replay() {
        let fixture = Fixture::new();
        let mut index = fixture.index(2);
        let previous = fixture.checkpoint(2);
        let old_proof = index.ledger().prove("pay", None, None).unwrap();
        let outcome = index
            .synchronize(previous, &fixture.blocks[2..], fixture.target)
            .unwrap();
        let expected = fixture.checkpoint(fixture.blocks.len());
        assert_eq!(
            outcome,
            SyncOutcome {
                previous,
                common: previous,
                checkpoint: expected,
                discarded_blocks: 0,
                applied_blocks: fixture.blocks.len() - 2,
            },
        );
        assert_eq!(index.ledger().checkpoint(), expected);
        assert!(proof::verify(expected, "pay", None, &old_proof).is_err());
    }

    #[test]
    fn committed_transfer_is_discovered_without_a_separate_index_notification() {
        let fixture = Fixture::new();
        let mut index = fixture.index(7);
        let previous = fixture.checkpoint(7);
        let updated = fixture.checkpoint(8);
        let mut stale = index.ledger().prove("pay", None, None).unwrap();
        let committed_transfer = &fixture.blocks[7];
        let mut omitted = committed_transfer.clone();
        omitted.transactions.clear();

        assert!(index
            .synchronize(previous, &[omitted], updated.block)
            .is_err());
        assert_eq!(index.ledger().entry("pay"), stale.entry);
        assert_eq!(index.ledger().checkpoint(), previous);

        index
            .synchronize(
                previous,
                std::slice::from_ref(committed_transfer),
                updated.block,
            )
            .unwrap();
        assert_ne!(index.ledger().entry("pay"), stale.entry);
        assert_eq!(index.ledger().checkpoint(), updated);
        stale.checkpoint = updated;
        assert!(proof::verify(updated, "pay", None, &stale).is_err());
    }

    #[test]
    fn omitted_or_changed_block_cannot_reach_authenticated_target() {
        let fixture = Fixture::new();
        let previous = fixture.checkpoint(6);
        let suffix = &fixture.blocks[6..];
        let mut changed = suffix.to_vec();
        changed.last_mut().unwrap().transactions.clear();
        let mut index = fixture.index(6);
        for delta in [&suffix[1..], &suffix[..suffix.len() - 1], &changed[..]] {
            assert!(index.synchronize(previous, delta, fixture.target).is_err());
            assert_eq!(index.ledger().checkpoint(), previous);
        }
    }

    #[test]
    fn failure_after_valid_renewal_keeps_the_published_tip_intact() {
        let fixture = Fixture::new();
        let mut index = fixture.index(6);
        let previous = fixture.checkpoint(6);
        let prior_lease = index.ledger().entry("pay");
        let mut delta = fixture.blocks[6..8].to_vec();
        let candidate = delta.last_mut().unwrap();
        candidate.transactions[0].signatures.clear();
        let bad_target = candidate.id(previous.namespace);
        assert!(index.synchronize(previous, &delta, bad_target).is_err());
        assert_eq!(index.ledger().entry("pay"), prior_lease);
        assert_eq!(index.ledger().checkpoint(), previous);
        assert!(index
            .synchronize(previous, &fixture.blocks[6..], fixture.target)
            .is_ok());
    }

    #[test]
    fn same_height_fork_rolls_back_orphaned_zone_update() {
        let fixture = Fixture::new();
        let mut index = fixture.index(9);
        let old = fixture.checkpoint(9);
        let common = fixture.checkpoint(8);
        let original_proof = index.ledger().prove("pay", None, None).unwrap();
        let fork = Block {
            previous: common.block,
            height: old.height,
            transactions: Vec::new(),
        };
        let target = fork.id(common.namespace);
        assert_ne!(old.block, target);
        let mut branched = fixture.blocks[..8].to_vec();
        branched.push(fork.clone());
        let expected = Ledger::replay(fixture.policy.clone(), &branched, target)
            .unwrap()
            .checkpoint();
        let outcome = index.synchronize(common, &[fork], target).unwrap();
        assert_eq!(outcome.discarded_blocks, 1);
        assert_eq!(outcome.applied_blocks, 1);
        assert_eq!(outcome.checkpoint, expected);
        assert_ne!(old.state_root, expected.state_root);
        assert!(proof::verify(expected, "pay", None, &original_proof).is_err());
    }

    #[test]
    fn common_checkpoint_must_match_locally_verified_history() {
        let fixture = Fixture::new();
        let mut index = fixture.index(9);
        let old = fixture.checkpoint(9);
        let common = fixture.checkpoint(8);
        let forged_root = Checkpoint {
            state_root: Id([1; 32]),
            ..common
        };
        let foreign_namespace = Checkpoint {
            namespace: Id([1; 32]),
            ..common
        };
        let foreign_block = Checkpoint {
            block: Id([1; 32]),
            ..common
        };
        for anchor in [forged_root, foreign_namespace, foreign_block] {
            assert!(index.synchronize(anchor, &[], common.block).is_err());
            assert_eq!(index.ledger().checkpoint(), old);
        }
        let outcome = index.synchronize(common, &[], common.block).unwrap();
        assert_eq!(outcome.checkpoint, common);
        assert_eq!(outcome.discarded_blocks, 1);
        assert_eq!(outcome.applied_blocks, 0);
    }

    #[test]
    fn retained_tip_root_must_match_authenticated_checkpoint() {
        let fixture = Fixture::new();
        let current = Checkpoint {
            state_root: Id([1; 32]),
            ..fixture.checkpoint(9)
        };
        assert!(SyncIndex::from_retained(fixture.policy, &fixture.blocks, current).is_err());
    }
}
