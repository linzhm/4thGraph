//! Read-only verifier for the public fixture export. Never selects a chain.
use crate::{
    leased_zone::{self, Head, Proof},
    owner_step::check_v11,
    proof::{zone_root, Record, RecordKey},
    signed_zone::{verify_a, Publication},
};
use serde_json::{json, Value};
use std::{fs, path::Path};

type Error = Box<dyn std::error::Error>;
pub const NAME: &str = "api.pay.mo";
/// This fixture has no authenticated current lease lineage. No address accessor.
pub struct SavedOwner {
    packet: Value,
    report: Value,
}
impl SavedOwner {
    pub fn packet(&self) -> &Value {
        &self.packet
    }
    pub fn report(&self) -> &Value {
        &self.report
    }
    pub fn from_peer(packet: Value) -> Result<Self, Error> {
        let pins: Value = serde_json::from_str(include_str!("../tests/signed-zone-local.json"))?;
        Self::check(
            packet,
            serde_json::from_str(include_str!("../scripts/namespace-app/proof.json"))?,
            include_bytes!("../scripts/namespace-app/heads.json"),
            pins["policy"].as_str().ok_or("policy")?,
        )
    }
    fn check(
        packet: Value,
        original: Proof,
        heads: &[u8],
        policy_text: &str,
    ) -> Result<Self, Error> {
        if packet.as_object().map(|o| o.len()) != Some(3) {
            return Err("invalid packet".into());
        }
        let pins: Value = serde_json::from_str(include_str!("../tests/signed-zone-local.json"))?;
        let [parent, mut child]: [Head; 2] =
            serde_json::from_str(include_str!("../scripts/namespace-app/heads.json"))?;
        let selected: [Head; 2] = serde_json::from_slice(heads)?;
        // These heads describe the original static Zone. The local signed test
        // replaces the child's record tree with a single apex policy.
        if selected != [parent.clone(), child.clone()] {
            return Err("different local view".into());
        }
        let policy_text = policy_text.to_owned();
        if policy_text != pins["policy"] {
            return Err("different local policy".into());
        }
        let rows = [Record {
            key: RecordKey {
                relative: "@".into(),
                kind: "YNSOFFLINE".into(),
            },
            value: policy_text,
        }];
        child.zone_root = zone_root(&rows)?;
        let parent_rows = [Record {
            key: RecordKey {
                relative: "pay".into(),
                kind: leased_zone::DELEGATION_KIND.into(),
            },
            value: original.cut.value.clone().ok_or("missing delegation")?,
        }];
        let mut policy = leased_zone::prove(&parent_rows, Some(&rows), "pay.mo", "YNSOFFLINE")?;
        policy.cut = original.cut;
        let cut = leased_zone::prove(&rows, None, "api.pay", "A")?.cut;
        let record = serde_json::from_value(packet["proof"].clone())?;
        let signed = Publication {
            policy: &policy,
            record: &record,
            child_cut: &cut,
            authorization: &serde_json::from_value(packet["authorization"].clone())?,
            snapshot: &serde_json::from_value(packet["snapshot"].clone())?,
        };
        verify_a(
            [&parent, &child],
            (parent.chain, parent.target, parent.height),
            pins["owner"].as_str().ok_or("owner pin")?,
            "pay.mo",
            "api.pay.mo",
            (111, 112),
            &signed,
        )?;
        if serde_json::to_value(&record)? != serde_json::to_value(&original.record)? {
            return Err("different record opening".into());
        }
        let report = json!({"name":"api.pay.mo","lease":child.outpoint,"snapshot_height":child.height,
        "scope":"synthetic_leased_zone","publication":"verified_at_test_interval",

        "missing":["root_parent","same_name_lineage","trusted_checkpoint","block_coverage","unspent_paths"],
        "chain_verified":false,"resolution":"unavailable"});
        Ok(Self { packet, report })
    }
    pub fn read(dir: &Path) -> Result<Self, Error> {
        let file = |name: &str| -> Result<Vec<u8>, Error> {
            use std::io::Read;
            let max = if name.ends_with(".hex") {
                1200000
            } else {
                65536
            };
            let mut buf = Vec::new();
            fs::File::open(dir.join(name))?
                .take(max + 1)
                .read_to_end(&mut buf)?;
            if buf.len() as u64 > max {
                return Err("oversized member".into());
            }
            Ok(buf)
        };
        let original: Proof = serde_json::from_slice(&file("pay.mo/proof.json")?)?;
        let raw = file("pay.mo/packet.json")?;
        let mut packet: Value = serde_json::from_slice(&raw)?;
        packet.sort_all_objects();
        if packet.as_object().map(|v| v.len()) != Some(3) || serde_json::to_vec(&packet)? != raw {
            return Err("unexpected signed packet encoding".into());
        }

        let mut saved = Self::check(
            packet,
            original,
            &file("pay.mo/heads.json")?,
            std::str::from_utf8(&file("pay.mo/policy.txt")?)?,
        )?;
        let rows = |name: &str| -> Result<Vec<Vec<u8>>, Box<dyn std::error::Error>> {
            Ok(String::from_utf8(file(name)?)?
                .lines()
                .map(hex::decode)
                .collect::<Result<Vec<_>, _>>()?)
        };
        let base = rows("money-v11/base.hex")?;
        let moved = rows("money-v11/transfer.hex")?;
        if moved.len() != 1 {
            return Err("missing or extra transfer".into());
        }
        let history = check_v11("money.", &base, &moved[0])?;

        saved.report["separate_history"] =
            json!({"terminal":history.terminal(),"endpoint":history.endpoint()});
        Ok(saved)
    }
}
