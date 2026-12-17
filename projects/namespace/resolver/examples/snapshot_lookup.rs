mod snapshot;
#[cfg(test)]
use snapshot::QUERY;
use snapshot::{fixture, historical, query};

// Match the local namespace-app resolve response. Only the caller selects a view.
fn site(name: &str, view: &str) -> serde_json::Value {
    use namespace_reference::Request;
    use serde_json::{Value, json};
    use sha2::{Digest, Sha256};
    use std::io::Read;
    let unavailable = |reason: &str| json!({
        "name":name,"kind":"A","resolution":"unavailable","reason":reason,
        "snapshot":view,"chain_verified":false,"connection":"unavailable",
        "peer_authentication":"unverified"
    });
    let heads = match view {
        "leased-99" => serde_json::from_str(include_str!("../scripts/namespace-app/heads-99.json")).unwrap(),
        "leased-100" => snapshot::pinned_heads(),
        _ => return unavailable("no_trusted_snapshot"),
    };
    let checked = || -> Option<Value> {
        let mut raw = Vec::new();
        std::io::stdin().take(65537).read_to_end(&mut raw).ok()?;
        if raw.len() > 65536 { return None; }
        let answer: Value = serde_json::from_slice(&raw).ok()?;
        if answer["type"] != "freeform" { return None; }
        let proof = serde_json::from_value(answer["result"]["proof"].clone()).ok()?;
        let row = query(name, true, &heads, &proof).ok()?;
        let [parent, child] = heads;
        if row["resolution"] != "verified" || row["zone_root"] != json!(child.zone_root) {
            return None;
        }
        let evidence = serde_json::to_string(&Request::VerifyLeasedZone {
            parent, child: Some(child.clone()), name: name.into(), kind: "A".into(),
            proof: Box::new(proof),
        }).ok()?;
        Some(json!({
            "name":name,"kind":"A","value":row["record"]["value"],
            "resolution":"verified","scope":"synthetic_leased_zone",
            "height":child.height,"zone_root":child.zone_root,"chain_verified":false,
            "address_evidence":{"sha256":format!("{:x}", Sha256::digest(evidence.as_bytes())),
                                "request_utf8":evidence},
            "expected_peer":null,"peer_authentication":"unverified","connection":"unavailable"
        }))
    };
    checked().unwrap_or_else(|| unavailable("no_verified_record"))
}

fn main() -> Result<(), String> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let row = match args.as_slice() {
        [op,name,flag,path] if matches!(op.as_str(),"lookup"|"resolve") && flag=="--owner-dir" => {
            use namespace_reference::saved_owner::{SavedOwner,NAME};
            if name!=NAME { return Err("no matching owner fixture".into()); }
            SavedOwner::read(std::path::Path::new(path)).map_err(|e|e.to_string())?.report().clone()
        }
        [op,name,flag,select,view] if op=="site" && flag=="--overlay-stdin" && select=="--snapshot" => site(name,view),
        [op,name,flag,extra @ ..] if matches!(op.as_str(),"lookup"|"resolve") && flag=="--overlay-stdin" && (extra.is_empty() || extra==["--snapshot","leased-99"] || extra==["--snapshot","signed-100"]) => {
            use std::io::Read;
            let mut raw=Vec::new();
            std::io::stdin().take(65537).read_to_end(&mut raw).map_err(|e|e.to_string())?;
            if raw.len()>65536 { return Err("oversized lookup answer".into()); }
            let answer:serde_json::Value=serde_json::from_slice(&raw).map_err(|e|e.to_string())?;
            if extra==["--snapshot","signed-100"] {
                use namespace_reference::saved_owner::{SavedOwner,NAME};
                if name!=NAME || answer["type"]!="freeform" {return Err("different signed fixture selection".into());}
                let saved=SavedOwner::from_peer(answer["result"].clone()).map_err(|e|e.to_string())?;
                println!("{}",saved.report());
                return Ok(());
            }
            if answer["type"]!="freeform" || !answer["result"]["proof"].is_object() {
                return Err("Zone proof unavailable".into());
            }
            // Ignore the service's advertised value. Only the pinned heads authorize the record.
            let proof=serde_json::from_value(answer["result"]["proof"].clone()).map_err(|e|e.to_string())?;
            let heads=if extra.is_empty(){snapshot::pinned_heads()}else{
                serde_json::from_str(include_str!("../scripts/namespace-app/heads-99.json")).unwrap()
            };
            let mut row=query(name,op=="resolve",&heads,&proof)?;
            row["source"]=serde_json::json!("overlay_answer_offline");
            row
        }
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
                "usage: snapshot_lookup site <name> --overlay-stdin --snapshot leased-99|leased-100|testnet OR snapshot_lookup <lookup|resolve> <name> [--overlay-stdin [--snapshot leased-99] | --snapshot v9-free|v9-open]"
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
