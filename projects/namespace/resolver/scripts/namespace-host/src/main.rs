//! No relationship or command endpoint is accepted from the CLI.
use anyhow::{Result, ensure};
use mosaic_hosted_node::NodeOwner;
use namespace_host::{HostResolver, Query};
use std::sync::Arc;
use namespace_reference::types::Id;
use namespace_reference::{Request, leased_zone::Head};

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
        args.len() == 2 && args[0] == "resolve",
        "usage: namespace-host resolve NAME"
    );
    let node = Arc::new(NodeOwner::new().await?);
    let resolver = HostResolver::new(node, [fixture()?])?;
    let record = resolver.lookup_a(&args[1]).await?;
    let head = record.authority();
    println!(
        "{}",
        serde_json::json!({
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
