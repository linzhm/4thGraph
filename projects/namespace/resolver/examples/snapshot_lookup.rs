//! Read-only local companion to the Hosted leased-zone fixture. No DNS fallback.
use namespace_reference::leased_zone::{verify, Head, Lookup, Proof};
use serde_json::{json, Value};

const QUERY: &str = "api.pay.mo";
const HEADS: &str = include_str!("../scripts/namespace-app/heads.json");
const PROOF: &str = include_str!("../scripts/namespace-app/proof.json");

fn query(
    name: &str,
    resolve: bool,
    [parent, child]: &[Head; 2],
    proof: &Proof,
) -> Result<Value, String> {
    let mut row = json!({
        "scope":"synthetic_leased_zone", "name":name, "snapshot_height":parent.height,
        "chain_verified":false, "auction":"unknown", "registration":"unknown",
        "expiry_height":null, "zone_root":null, "resolution":"unknown_name"
    });
    // The saved proof is keyed relative to the parent. Pin the complete query
    // before calling the resolver, including the outer label.
    if name != QUERY {
        return Ok(row);
    }
    row["resolution"] = json!("evidence_unavailable");
    let answer = verify(parent, Some(child), name, "A", proof)?;
    let authority = match answer {
        Lookup::Expired { authority, expiry } => {
            row["registration"] = json!("expired");
            row["resolution"] = json!("expired");
            row["expiry_height"] = json!(expiry);
            row["expired_authority"] = json!(if authority == parent { "mo" } else { "pay.mo" });
            return Ok(row);
        }
        Lookup::EvidenceUnavailable => return Ok(row),
        Lookup::RecordAbsent { authority } => {
            row["resolution"] = json!("record_absent");
            authority
        }
        Lookup::Record { authority, value } => {
            row["resolution"] = json!("verified");
            if resolve {
                row["record"] = json!({"kind":"A", "value":value.parse::<std::net::Ipv4Addr>().map_err(|e| e.to_string())?});
            }
            authority
        }
    };
    row["registration"] = json!("leased");
    row["expiry_height"] = json!(authority.expiry_height);
    row["zone_root"] = json!(authority.zone_root);
    Ok(row)
}

fn fixture() -> ([Head; 2], Proof) {
    (
        serde_json::from_str(HEADS).unwrap(),
        serde_json::from_str(PROOF).unwrap(),
    )
}

// Historical display only. No replay, chain lookup or cross-snapshot fallback.
fn historical(name: &str, stage: &str) -> Result<Value, String> {
    let archive: Value = serde_json::from_str(include_str!("../../docs/offline-path-open-v9.json"))
        .map_err(|e| e.to_string())?;
    let initial = &archive["initial"];
    let plan = initial["plan"].as_array().ok_or("missing plan")?;
    let [.., free, open] = plan.as_slice() else {
        return Err("missing historical stages".into());
    };
    if initial["role"] != "opened"
        || free["action"] != "EXPAND"
        || open["action"] != "OPEN"
        || open["spent_free"].is_null()
        || free["created_free"] != open["spent_free"]
        || open["terminal"] != initial["terminal"]
    {
        return Err("inconsistent historical snapshot".into());
    }
    let mut row = json!({"scope":stage,"name":name,"chain_verified":false,
        "snapshot_height":null,"registration":"unknown","auction":"unknown",
        "resolution":"unknown_name","expiry_height":null,"zone_root":null});
    if name == initial["terminal"] {
        row["registration"] = json!("unleased");
        row["auction"] = json!(if stage == "v9-open" {
            "open"
        } else {
            "not_opened"
        });
        row["resolution"] = json!("not_leased");
    }
    Ok(row)
}

fn main() -> Result<(), String> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let row = match args.as_slice() {
        [op, name] if matches!(op.as_str(), "lookup" | "resolve") => {
            let (heads, proof) = fixture();
            query(name, op == "resolve", &heads, &proof)?
        }
        [op, name, flag, stage]
            if matches!(op.as_str(), "lookup" | "resolve")
                && flag == "--snapshot"
                && matches!(stage.as_str(), "v9-free" | "v9-open") =>
        {
            historical(name, stage)?
        }
        _ => {
            return Err(
                "usage: snapshot_lookup <lookup|resolve> <name> [--snapshot v9-free|v9-open]"
                    .into(),
            )
        }
    };
    println!("{}", row);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn historical_names_never_resolve() {
        for (stage, status) in [("v9-free", "not_opened"), ("v9-open", "open")] {
            let row = historical("money.", stage).unwrap();
            assert_eq!(row["auction"], status);
            assert!(row.get("record").is_none());
            assert_eq!(
                historical(QUERY, stage).unwrap()["resolution"],
                "unknown_name"
            );
        }
    }

    #[test]
    fn same_snapshot() {
        let (heads, proof) = fixture();
        let info = query(QUERY, false, &heads, &proof).unwrap();
        let answer = query(QUERY, true, &heads, &proof).unwrap();
        assert_eq!(info["zone_root"], answer["zone_root"]);
        assert_eq!(info["expiry_height"], 150);
        assert_eq!(info["registration"], "leased");
        assert!(info.get("record").is_none());
        assert_eq!(answer["record"]["value"], "192.0.2.56");
    }

    #[test]
    fn expiry_boundary() {
        for slot in 0..2 {
            let (mut heads, proof) = fixture();
            // Synthetic expiry boundary only. Do not modify the saved snapshot.
            heads[slot].expiry_height = 100;
            let row = query(QUERY, true, &heads, &proof).unwrap();
            assert_eq!(row["resolution"], "expired");
            assert!(row.get("record").is_none());
            assert!(row["zone_root"].is_null());
        }
    }

    #[test]
    fn no_fallback() {
        let (heads, mut proof) = fixture();
        let row = query("api.pay.other", true, &heads, &proof).unwrap();
        assert_eq!(row["registration"], "unknown");
        assert!(row.get("record").is_none());
        proof.record.as_mut().unwrap().value = Some("192.0.2.99".into());
        assert!(query(QUERY, true, &heads, &proof).is_err());
        proof.record = None;
        let row = query(QUERY, true, &heads, &proof).unwrap();
        assert_eq!(row["resolution"], "evidence_unavailable");
        assert!(row.get("record").is_none());
    }
}
