//! No relationship or command endpoint is accepted from the CLI.
use anyhow::{Result, ensure};
#[cfg(target_os = "linux")]
use mosaic_hosted_node::NodeOwner;
use namespace_host::{HostResolver, Query};
use namespace_reference::types::Id;
use namespace_reference::{Request, leased_zone::Head};
#[cfg(target_os = "linux")]
use std::sync::Arc;

// Synthetic deployment inputs are fixed independently of the lookup argument.
fn fixture() -> Result<Query> {
    let name = String::from("api.pay.mo");
    let (parent, child): (Head, Head) =
        serde_json::from_slice(include_bytes!("../../namespace-app/heads.json"))?;
    let evidence = serde_json::to_vec(&Request::VerifyLeasedZone {
        name: name.clone(),
        kind: "A".into(),
        parent: parent.clone(),
        child: Some(child.clone()),
        proof: serde_json::from_slice(include_bytes!("../../namespace-app/proof.json"))?,
    })?;
    Ok(Query {
        name,
        parent,
        child,
        evidence,
    })
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<()> {
    let args = std::env::args().skip(1).collect::<Vec<_>>();
    ensure!(
        args.len() == 2,
        "usage: namespace-host resolve-local NAME or resolve NAME (Linux)"
    );
    let resolver = match args[0].as_str() {
        "resolve-local" => HostResolver::local_snapshot([fixture()?])?,
        #[cfg(target_os = "linux")]
        "resolve" => HostResolver::new(Arc::new(NodeOwner::new().await?), [fixture()?])?,
        _ => {
            anyhow::bail!("unsupported route; use resolve-local explicitly for the saved snapshot")
        }
    };
    let record = resolver.lookup_a(&args[1]).await?;
    let head = record.authority();
    println!(
        "{}",
        serde_json::json!({
            "route":args[0], "chain_verified":false, "expiry_height":head.expiry_height,
            "scope":"synthetic_leased_zone", "name":record.name(),"kind":"A",
            "value":record.address(), "height":head.height,"target":head.target,
            "zone_root":head.zone_root, "resolution":"verified",
            "address_evidence":{"sha256":String::from(Id(record.evidence_sha256())), "length":record.evidence().len()},
            "locator":{"ipv4":record.address(),"port":null,"transport":null},
            "mchp_access":null,"peer_authentication":"unverified","match_mounted":false
        })
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn selected_snapshot_only() -> Result<()> {
        let host = HostResolver::local_snapshot([fixture()?])?;
        let record = host.lookup_a("api.pay.mo").await?;
        assert_eq!(record.address().to_string(), "192.0.2.56");
        assert!(host.lookup_current_a("api.pay.mo", None).err().unwrap().to_string()
            .contains("evidence_unavailable"));
        assert_eq!(record.authority().height, 100);
        assert_eq!(record.authority().expiry_height, 150);
        assert_eq!(
            String::from(Id(record.evidence_sha256())),
            "d456aae775bed4f9263f32719ed8a4e41530dce5362333178fa863e77f238775"
        );
        let error = host.lookup_a("api.pay.other").await.err().unwrap();
        assert_eq!(error.to_string(), "name outside local selection");
        Ok(())
    }

    #[tokio::test]
    async fn either_expired_head_stops_lookup() -> Result<()> {
        for parent_expired in [false, true] {
            let mut input = fixture()?;
            let selected = if parent_expired {
                &mut input.parent
            } else {
                &mut input.child
            };
            selected.expiry_height = selected.height;
            let Request::VerifyLeasedZone {
                name, kind, proof, ..
            } = serde_json::from_slice(&input.evidence)?
            else {
                unreachable!()
            };
            input.evidence = serde_json::to_vec(&Request::VerifyLeasedZone {
                parent: input.parent.clone(),
                child: Some(input.child.clone()),
                name,
                kind,
                proof,
            })?;
            let host = HostResolver::local_snapshot([input])?;
            let error = host.lookup_a("api.pay.mo").await.err().unwrap();
            assert_eq!(error.to_string(), "lease expired at height 100");
        }
        Ok(())
    }
}
