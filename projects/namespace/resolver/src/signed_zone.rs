//! Offline signed-zone-v1 A record check relative to independently selected
//! heads and a pinned compressed owner key. No issuance or freshness claim.
use crate::{
    leased_zone::{self, Head, Lookup, Proof},
    proof::{verify_zone_record, RecordKey, ZoneProof},
    types::{is_label, Id, Result},
};
use k256::ecdsa::{signature::Verifier, Signature, VerifyingKey};
use serde::Deserialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

const PROFILE: &str = "signed-zone-v1";
const MAX: u64 = (1 << 53) - 1;
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Signed {
    body: Value,
    signature: String,
}

pub struct Publication<'a> {
    pub policy: &'a Proof,
    pub authorization: &'a Signed,
    pub snapshot: &'a Signed,
    pub record: &'a ZoneProof,
    pub child_cut: &'a ZoneProof,
}

fn message(domain: &str, body: &Value) -> Vec<u8> {
    let mut body = body.clone();
    body.sort_all_objects();
    format!("YNS/signed-zone/v1/{domain}\0{body}").into_bytes()
}
fn digest(domain: &str, body: &Value) -> String {
    hex::encode(Sha256::digest(message(domain, body)))
}
/// Strict compressed SEC1 representation used for signatures and HASH160.
pub fn compressed_key(key: &str) -> Result<[u8; 33]> {
    let mut bytes = [0; 33];
    hex::decode_to_slice(key, &mut bytes).map_err(|_| "key")?;
    if hex::encode(bytes) != key {
        return Err("noncanonical key".into());
    }
    VerifyingKey::from_sec1_bytes(&bytes).map_err(|_| "key")?;
    Ok(bytes)
}
fn check(domain: &str, packet: &Signed, key: &str) -> Result<()> {
    let bytes = compressed_key(key)?;
    let der = hex::decode(&packet.signature).map_err(|_| "signature")?;
    let sig = Signature::from_der(&der).map_err(|_| "DER")?;
    if sig.normalize_s().is_some() || hex::encode(sig.to_der().as_bytes()) != packet.signature {
        return Err("noncanonical signature or key".into());
    }
    VerifyingKey::from_sec1_bytes(&bytes)
        .map_err(|_| "key")?
        .verify(&message(domain, &packet.body), &sig)
        .map_err(|_| format!("invalid {domain} signature"))
}
fn number(v: &Value, k: &str) -> Result<u64> {
    v[k].as_u64()
        .filter(|n| *n <= MAX)
        .ok_or_else(|| format!("invalid {k}"))
}

pub fn verify_a<'a>(
    heads: [&Head; 2],
    selected: (Id, Id, u32),
    owner: &str,
    apex: &str,
    name: &str,
    utc: (u64, u64),
    p: &Publication<'a>,
) -> Result<&'a str> {
    let [parent, child] = heads;
    if (parent.chain, parent.target, parent.height) != selected {
        return Err("wrong checkpoint".into());
    }
    let relative = name
        .strip_suffix(apex)
        .and_then(|v| v.strip_suffix('.'))
        .filter(|v| is_label(v))
        .ok_or("outside child")?;
    let policy = match leased_zone::verify(parent, Some(child), apex, "YNSOFFLINE", p.policy)? {
        Lookup::Record { authority, value } if authority == child => value,
        _ => return Err("missing child policy".into()),
    };
    let key = |kind: &str| RecordKey {
        relative: relative.into(),
        kind: kind.into(),
    };
    verify_zone_record(
        child.zone_root,
        &key(leased_zone::DELEGATION_KIND),
        p.child_cut,
    )?;
    if p.child_cut.value.is_some() {
        return Err("deeper delegation".into());
    }
    let mut pol: Value = serde_json::from_str(policy).map_err(|_| "policy")?;
    pol.sort_all_objects();
    let kinds = &pol["record_types"];
    if pol.to_string() != policy
        || pol.as_object().map(|m| m.len()) != Some(7)
        || pol["profile"] != PROFILE
        || !(kinds == &json!(["A"]) || kinds == &json!(["A", "AAAA"]))
    {
        return Err("unsupported policy".into());
    }
    let context = json!({"network":child.chain,"namespace_root":parent.root,"zone":apex,"child_root":child.root,
        "child_round":child.round_id,"rules":child.rules,"outpoint":child.outpoint});
    let auth = json!({"profile":PROFILE,"context":context,"policy_digest":digest("policy",&pol),"owner_pubkey":owner});
    if p.authorization.body != auth {
        return Err("owner or scope mismatch".into());
    }
    check("authorization", p.authorization, owner)?;
    let b = &p.snapshot.body;
    let start = number(b, "not_before")?;
    let end = number(b, "not_after")?;
    let lifetime = number(&pol, "max_record_lifetime")?;
    let ttl = number(&pol, "max_advertised_ttl")?;
    if b.as_object().map(|m| m.len()) != Some(7)
        || b["profile"] != PROFILE
        || b["authorization_digest"] != digest("authorization", &auth)
        || number(b, "sequence")? == 0
        || start < number(&pol, "not_before")?
        || end > number(&pol, "policy_not_after")?
        || start > utc.0
        || utc.0 > utc.1
        || utc.1 >= end
        || end - start > lifetime
        || lifetime > u32::MAX as u64
        || number(b, "ttl")? > ttl
        || ttl > u32::MAX as u64
    {
        return Err("snapshot scope or time".into());
    }
    check(
        "snapshot",
        p.snapshot,
        pol["agent_pubkey"].as_str().ok_or("publisher")?,
    )?;
    let root: Id = serde_json::from_value(b["zone_root"].clone()).map_err(|_| "record root")?;
    verify_zone_record(root, &key("A"), p.record)?;
    let addr = p.record.value.as_deref().ok_or("missing A")?;
    addr.parse::<std::net::Ipv4Addr>()
        .map_err(|_| "invalid A")?;
    Ok(addr)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::proof::{prove_zone_record, zone_leaves, zone_root, Record};
    #[test]
    fn python_signed_zone() {
        let f: Value =
            serde_json::from_str(include_str!("../tests/signed-zone-local.json")).unwrap();
        let [p, mut c]: [Head; 2] =
            serde_json::from_str(include_str!("../scripts/namespace-app/heads.json")).unwrap();
        let mut policy: Proof =
            serde_json::from_str(include_str!("../scripts/namespace-app/proof.json")).unwrap();
        let record = policy.record.take().unwrap();
        let records = [Record {
            key: RecordKey {
                relative: "@".into(),
                kind: "YNSOFFLINE".into(),
            },
            value: f["policy"].as_str().unwrap().into(),
        }];
        c.zone_root = zone_root(&records).unwrap();
        let leaves = zone_leaves(&records).unwrap();
        policy.record = Some(prove_zone_record(&leaves, &records, &records[0].key).unwrap());
        let cut = prove_zone_record(
            &leaves,
            &records,
            &RecordKey {
                relative: "api".into(),
                kind: leased_zone::DELEGATION_KIND.into(),
            },
        )
        .unwrap();
        for d in ["authorization", "snapshot"] {
            assert_eq!(
                hex::encode(message(d, &f[d]["body"])),
                f[format!("{d}_message")]
            );
        }
        let mut a: Signed = serde_json::from_value(f["authorization"].clone()).unwrap();
        let s: Signed = serde_json::from_value(f["snapshot"].clone()).unwrap();
        let owner = f["owner"].as_str().unwrap();
        let view = (p.chain, p.target, p.height);
        let run = |h: &Head, v, k: &str, r: &ZoneProof, auth: &Signed, snapshot: &Signed| {
            verify_a(
                [&p, h],
                v,
                k,
                "pay.mo",
                "api.pay.mo",
                (111, 112),
                &Publication {
                    policy: &policy,
                    authorization: auth,
                    snapshot,
                    record: r,
                    child_cut: &cut,
                },
            )
            .map(str::to_owned)
        };
        assert_eq!(run(&c, view, owner, &record, &a, &s).unwrap(), "192.0.2.56");
        assert!(run(&c, view, &format!("03{}", &owner[2..]), &record, &a, &s).is_err());
        assert!(run(
            &c,
            (Id([9; 32]), p.target, p.height),
            owner,
            &record,
            &a,
            &s
        )
        .is_err());
        assert!(run(&c, (p.chain, p.target, 101), owner, &record, &a, &s).is_err());
        let mut other = c.clone();
        other.outpoint.vout += 1;
        assert!(run(&other, view, owner, &record, &a, &s).is_err());
        let bad = serde_json::from_value(f["wrong_snapshot"].clone()).unwrap();
        assert_eq!(
            run(&c, view, owner, &record, &a, &bad).unwrap_err(),
            "invalid snapshot signature"
        );
        let mut changed = record.clone();
        changed.value = Some("192.0.2.57".into());
        assert!(run(&c, view, owner, &changed, &a, &s).is_err());
        a.signature = f["wrong_signature"].as_str().unwrap().into();
        assert_eq!(
            run(&c, view, owner, &record, &a, &s).unwrap_err(),
            "invalid authorization signature"
        );
    }
}
