mod snapshot;
use snapshot::{fixture, historical, query};
#[cfg(test)]
use snapshot::QUERY;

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
