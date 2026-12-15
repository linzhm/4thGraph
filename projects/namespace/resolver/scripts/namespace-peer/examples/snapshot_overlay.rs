//! Pipe the existing local address-evidence packet to the peer consumer.
#[path = "../../../examples/snapshot/mod.rs"]
mod snapshot;

use namespace_peer_observation::{Observation, resolve};
use namespace_reference::{
    Request,
    leased_zone::{Head, Proof},
};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{future::Ready, io::Read};

fn lookup(name: &str, heads: &[Head; 2], proof: &Proof) -> Result<Value, String> {
    let mut row = snapshot::query(name, false, heads, proof)?;
    if row["resolution"] == "verified" {
        let evidence = serde_json::to_string(&Request::VerifyLeasedZone {
            parent: heads[0].clone(),
            child: Some(heads[1].clone()),
            name: name.into(),
            kind: "A".into(),
            proof: Box::new(proof.clone()),
        })
        .map_err(|e| e.to_string())?;
        row["address_evidence"] = json!({
            "request_utf8": evidence,
            "sha256":format!("{:x}",Sha256::digest(evidence.as_bytes()))
        });
    }
    Ok(row)
}

fn local(name: &str, stage: &str) -> Result<Value, String> {
    match stage {
        "synthetic_leased_zone" => {
            let (heads, proof) = snapshot::fixture();
            lookup(name, &heads, &proof)
        }
        "v9-open" | "v9-free" => snapshot::historical(name, stage),
        _ => Err("unsupported local snapshot".into()),
    }
}

async fn consume(name: &str, stage: &str, packet: Value) -> Result<Value, String> {
    // The CLI selects both the full name and the source, independently of the pipe.
    let mut row = local(name, stage)?;
    if row != packet {
        return Err("lookup differs from selected local snapshot".into());
    }
    if let Some(evidence) = packet["address_evidence"]["request_utf8"].as_str() {
        let ([parent, child], _) = snapshot::fixture();
        let (value, observation) = resolve::<fn() -> Ready<Option<bool>>, _>(
            name,
            &parent,
            &child,
            evidence.as_bytes(),
            None,
        )
        .await?;
        if observation != Observation::ResolvedOnly {
            return Err("unexpected peer match".into());
        }
        row["value"] = json!(
            value
                .parse::<std::net::Ipv4Addr>()
                .map_err(|e| e.to_string())?
        );
        row["height"] = json!(child.height);
        row["target"] = json!(child.target);
        row["kind"] = json!("A");
        row["peer_authentication"] = json!("unverified");
        row["connection"] = json!("unavailable");
        row["address_evidence"]
            .as_object_mut()
            .unwrap()
            .remove("request_utf8");
    }
    Ok(row)
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<(), String> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let (action, name, stage) = match args.as_slice() {
        [op, name] => (op, name, "synthetic_leased_zone"),
        [op, name, flag, stage] if flag == "--snapshot" => (op, name, stage.as_str()),
        _ => {
            return Err("snapshot_overlay lookup|resolve NAME [--snapshot v9-open|v9-free]".into());
        }
    };
    let row = match action.as_str() {
        "lookup" => local(name, stage)?,
        "resolve" => {
            let mut input = Vec::new();
            std::io::stdin()
                .take(65537)
                .read_to_end(&mut input)
                .map_err(|e| e.to_string())?;
            if input.len() > 65536 {
                return Err("oversized packet".into());
            }
            consume(
                name,
                stage,
                serde_json::from_slice(&input).map_err(|e| e.to_string())?,
            )
            .await?
        }
        _ => return Err("expected lookup or resolve".into()),
    };
    println!("{row}");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[tokio::test]
    async fn check_pipe() {
        let name = snapshot::QUERY;
        let stage = "synthetic_leased_zone";
        let mut packet = local(name, stage).unwrap();
        let row = consume(name, stage, packet.clone()).await.unwrap();
        assert_eq!(row["value"], "192.0.2.56");
        assert_eq!(row["height"], 100);
        assert_eq!(
            row["address_evidence"]["sha256"],
            "d456aae775bed4f9263f32719ed8a4e41530dce5362333178fa863e77f238775"
        );
        assert!(
            consume("api.pay.other", stage, packet.clone())
                .await
                .is_err()
        );
        packet["address_evidence"]["request_utf8"] = json!("{}");
        assert!(consume(name, stage, packet).await.is_err());
    }

    #[tokio::test]
    async fn no_resolution() {
        for (name, scope, status) in [
            ("money.", "v9-open", "not_leased"),
            ("other", "synthetic_leased_zone", "unknown_name"),
        ] {
            let row = consume(name, scope, local(name, scope).unwrap())
                .await
                .unwrap();
            assert_eq!(row["resolution"], status);
            assert!(row.get("value").is_none() && row.get("address_evidence").is_none());
        }
        let (mut heads, proof) = snapshot::fixture();
        heads[1].expiry_height = heads[1].height;
        let row = lookup(snapshot::QUERY, &heads, &proof).unwrap();
        assert_eq!(row["resolution"], "expired");
        assert!(row.get("address_evidence").is_none());
    }
}
