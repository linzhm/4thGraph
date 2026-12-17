//! Local selection only. The canonical head identities, creation positions and
//! checkpoint must come together from the trusted selector, never from BRC-24
//! or a BEEF inclusion response. No wire deserializer or topic admission.
use namespace_reference::{currentness as cs, leased_zone::Head};

pub struct SelectedLeases {
    pub heads: [Head; 2],
    pub created: [cs::Point; 2],
    pub checkpoint: cs::Checkpoint,
}

impl SelectedLeases {
    /// Independent read of the owner's original proof or result.proof alone.
    /// A Record is valid only relative to this selection. Production needs
    /// authenticated parent/child issuance and creation coordinates, a locally
    /// selected target, and complete spend coverage up through that target.
    /// SPV inclusion cannot supply these guarantees.
    pub fn read_owner<'a>(
        &'a self,
        paths: &[cs::Proof; 2],
        name: &str,
        kind: &str,
        evidence: &'a namespace_reference::leased_zone::Proof,
    ) -> Result<namespace_reference::leased_zone::Lookup<'a>, &'static str> {
        let [parent, child] = self.pinned_heads(paths)?;
        namespace_reference::leased_zone::verify(parent, Some(child), name, kind, evidence)
            .map_err(|_| "invalid delegation or zone proof")
    }

    /// Check both unspent paths against one locally selected spend index.
    /// This does not authenticate issuance. Namespace::ingest_snapshot still
    /// pins both complete heads; leased_zone::verify checks the fetched cut.
    pub fn pinned_heads(&self, paths: &[cs::Proof; 2]) -> Result<&[Head; 2], &'static str> {
        let c = self.checkpoint.coverage;
        if self.heads[0].outpoint == self.heads[1].outpoint {
            return Err("duplicate lease outpoint");
        }
        for ((head, created), path) in self.heads.iter().zip(self.created).zip(paths) {
            if (head.chain, head.target, head.height) != (c.chain, c.target, c.target_height)
                || head.height >= head.expiry_height
            {
                return Err("lease outside selected view or expired");
            }
            let query = cs::Query {
                outpoint: head.outpoint,
                created,
            };
            match cs::verify(self.checkpoint, query, path) {
                Ok(cs::Observation::Unspent) => (),
                Ok(cs::Observation::Spent { .. }) => return Err("lease already spent"),
                Err(_) => return Err("invalid lease currentness proof"),
            }
        }
        Ok(&self.heads)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use namespace_reference::types::Id;
    #[test]
    fn selected_pair_requires_both_current_at_one_target() {
        let heads: [Head; 2] =
            serde_json::from_str(include_str!("../../namespace-app/heads.json")).unwrap();
        let coverage = cs::Coverage {
            chain: heads[0].chain,
            anchor: Id([7; 32]),
            anchor_height: 90,
            target: heads[0].target,
            target_height: 100,
        };
        let ids = heads.each_ref().map(|h| h.outpoint);
        let created = [cs::Point {
            height: 98,
            transaction_index: 0,
        }; 2];
        for outpoint in ids {
            let bundle = cs::prove(
                coverage,
                &[cs::Spend {
                    outpoint,
                    at: cs::Point {
                        height: 99,
                        transaction_index: 1,
                    },
                }],
                &ids,
            )
            .unwrap();
            let mut state = SelectedLeases {
                heads: heads.clone(),
                created,
                checkpoint: bundle.checkpoint,
            };
            let mut paths = bundle.proofs.try_into().unwrap();
            assert_eq!(
                state.pinned_heads(&paths).unwrap_err(),
                "lease already spent"
            );
            paths.swap(0, 1);
            assert_eq!(
                state.pinned_heads(&paths).unwrap_err(),
                "invalid lease currentness proof"
            );
            state.heads[0].target = Id([8; 32]);
            assert_eq!(
                state.pinned_heads(&paths).unwrap_err(),
                "lease outside selected view or expired"
            );
        }
    }
}
