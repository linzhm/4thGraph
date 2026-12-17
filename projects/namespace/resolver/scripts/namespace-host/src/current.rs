//! Local selector inputs only. Never deserialize the accepted view or spend
//! checkpoint from an Overlay answer. Each BEEF ends at its Lease creation.
use super::{HostResolver, VerifiedA};
use anyhow::{Result, anyhow, ensure};
use namespace_reference::owner_step::CheckedTransfer;
use namespace_reference::{beef, currentness as cs, leased_zone::Head};

pub struct LeaseEvidence<'a> {
    /// Independent local pins for checking publication only. Neither an
    /// owner key nor an apex supplied here authenticates an issuance.
    pub owner_key: &'a str,
    pub apex: &'a str,
    pub utc: (u64, u64),
    /// Optional archival fragment for diagnostics only. A single terminal
    /// cannot establish the selected parent and child issuance histories.
    pub history: Option<&'a CheckedTransfer>,
    pub publication: Option<namespace_reference::signed_zone::Publication<'a>>,
    pub view: &'a beef::AcceptedView,
    pub checkpoint: cs::Checkpoint,
    pub inclusion: [&'a [u8]; 2],
    pub unspent: [&'a cs::Proof; 2],
}

impl LeaseEvidence<'_> {
    fn check(&self, heads: [&Head; 2]) -> Result<()> {
        let c = self.checkpoint.coverage;
        ensure!(
            self.view.target == String::from(c.target)
                && self.view.checkpoint.block_hash == String::from(c.anchor)
                && self.view.checkpoint.height == c.anchor_height
                && c.target_height
                    .checked_sub(c.anchor_height)
                    .map(|n| n as usize)
                    == Some(self.view.headers.len()),
            "different selected branch"
        );
        ensure!(heads[0].outpoint != heads[1].outpoint, "duplicate Lease");
        for (i, h) in heads.into_iter().enumerate() {
            ensure!(
                (h.chain, h.target, h.height) == (c.chain, c.target, c.target_height)
                    && h.height < h.expiry_height,
                "stale Lease selection"
            );
            let created = beef::creation_point(self.view.clone(), self.inclusion[i], h.outpoint)
                .map_err(|_| anyhow!("Lease inclusion unavailable"))?;
            let query = cs::Query {
                outpoint: h.outpoint,
                created,
            };
            ensure!(
                matches!(
                    cs::verify(self.checkpoint, query, self.unspent[i]),
                    Ok(cs::Observation::Unspent)
                ),
                "Lease not proven unspent"
            );
        }
        Ok(())
    }
}

impl HostResolver {
    /// Strict read cannot fall back to lookup_a's snapshot or a peer address.
    pub fn lookup_current_a(
        &self,
        name: &str,
        source: Option<&LeaseEvidence<'_>>,
    ) -> Result<VerifiedA> {
        let query = self
            .entries
            .get(name)
            .ok_or_else(|| anyhow!("name outside local selection"))?;
        let source =
            source.ok_or_else(|| anyhow!("evidence_unavailable: missing local chain view"))?;
        let heads = [&query.parent, &query.child];
        source.check(heads)?;
        let c = source.checkpoint.coverage;
        let packet = source
            .publication
            .as_ref()
            .ok_or_else(|| anyhow!("evidence_unavailable: missing signed Zone"))?;
        require_signed_owner(
            heads,
            (c.chain, c.target, c.target_height),
            source.owner_key,
            source.apex,
            name,
            source.utc,
            packet,
            source.history,
        )
    }
}

fn owner_hash160(owner: &str) -> Result<[u8; 20]> {
    use sha2::{Digest, Sha256};
    let key =
        namespace_reference::signed_zone::compressed_key(owner).map_err(anyhow::Error::msg)?;
    Ok(ripemd::Ripemd160::digest(Sha256::digest(key)).into())
}

fn require_signed_owner(
    heads: [&Head; 2],
    selected: (
        namespace_reference::types::Id,
        namespace_reference::types::Id,
        u32,
    ),
    owner: &str,
    apex: &str,
    name: &str,
    utc: (u64, u64),
    packet: &namespace_reference::signed_zone::Publication<'_>,
    history: Option<&CheckedTransfer>,
) -> Result<VerifiedA> {
    namespace_reference::signed_zone::verify_a(heads, selected, owner, apex, name, utc, packet)
        .map_err(anyhow::Error::msg)?;
    let history =
        history.ok_or_else(|| anyhow!("evidence_unavailable: signed Lease lineage unavailable"))?;
    ensure!(
        history.terminal() == apex && history.endpoint() == heads[1].outpoint,
        "evidence_unavailable: unrelated archived terminal"
    );
    // Match the holder who signed the authorization, never the agent
    // who signed the snapshot, even if that agent's key hashes correctly.
    ensure!(
        owner_hash160(owner)? == history.recipient_hash160(),
        "evidence_unavailable: different Lease owner"
    );
    // No production converter from deployment-root lineage to both
    // selected heads and the child owner HASH160. Never promote a pin.
    anyhow::bail!("evidence_unavailable: no authenticated parent/child issuance pair")
}

#[test]
fn valid_signatures_without_lineage_cannot_return_address() {
    use namespace_reference::{
        leased_zone::{self, Proof},
        proof::{Record, RecordKey, zone_root},
        signed_zone::Publication,
    };
    let f: serde_json::Value =
        serde_json::from_str(include_str!("../../../tests/signed-zone-local.json")).unwrap();
    let [parent, mut child]: [Head; 2] =
        serde_json::from_str(include_str!("../../namespace-app/heads.json")).unwrap();
    let original: Proof =
        serde_json::from_str(include_str!("../../namespace-app/proof.json")).unwrap();
    let rows = [Record {
        key: RecordKey {
            relative: "@".into(),
            kind: "YNSOFFLINE".into(),
        },
        value: f["policy"].as_str().unwrap().into(),
    }];
    child.zone_root = zone_root(&rows).unwrap();
    let parent_records = [Record {
        key: RecordKey {
            relative: "pay".into(),
            kind: leased_zone::DELEGATION_KIND.into(),
        },
        value: original.cut.value.unwrap(),
    }];
    let policy = leased_zone::prove(&parent_records, Some(&rows), "pay.mo", "YNSOFFLINE").unwrap();
    let cut = leased_zone::prove(&rows, None, "api.pay", "A").unwrap().cut;
    let packet = Publication {
        policy: &policy,
        record: original.record.as_ref().unwrap(),
        child_cut: &cut,
        authorization: &serde_json::from_value(f["authorization"].clone()).unwrap(),
        snapshot: &serde_json::from_value(f["snapshot"].clone()).unwrap(),
    };
    let err = require_signed_owner(
        [&parent, &child],
        (parent.chain, parent.target, parent.height),
        f["owner"].as_str().unwrap(),
        "pay.mo",
        "api.pay.mo",
        (111, 112),
        &packet,
        None,
    )
    .err()
    .unwrap();
    assert_eq!(
        err.to_string(),
        "evidence_unavailable: signed Lease lineage unavailable"
    );
}

#[test]
fn archived_recipient_is_not_the_zone_authorizer() {
    let f: serde_json::Value =
        serde_json::from_str(include_str!("../../../tests/signed-zone-local.json")).unwrap();
    let policy: serde_json::Value = serde_json::from_str(f["policy"].as_str().unwrap()).unwrap();
    let agent = policy["agent_pubkey"].as_str().unwrap();
    let recipient = [
        0x06, 0xaf, 0xd4, 0x6b, 0xcd, 0xfd, 0x22, 0xef, 0x94, 0xac, 0x12, 0x2a, 0xa1, 0x1f, 0x24,
        0x12, 0x44, 0xa3, 0x7e, 0xcc,
    ];
    assert_eq!(owner_hash160(agent).unwrap(), recipient);
    assert_ne!(
        owner_hash160(f["owner"].as_str().unwrap()).unwrap(),
        recipient
    );
    assert!(owner_hash160(&agent.to_uppercase()).is_err());
}
