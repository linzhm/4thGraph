// Offline replay of real SDK response bodies. Only the test selects heads.
#[cfg(not(target_os = "linux"))]
fn main() {
    panic!("requires Linux Hosted mounts")
}

#[cfg(target_os = "linux")]
#[tokio::main(flavor = "current_thread")]
async fn main() -> anyhow::Result<()> {
    use anyhow::ensure;
    use mosaic_hosted_node::NodeOwner;
    use namespace_host::{HostResolver, Query};
    use namespace_reference::{Request, leased_zone::Head};
    use serde_json::Value;
    use std::{fs, sync::Arc};

    const NAME: &str = "api.pay.mo";
    let views: [[Head; 2]; 2] = serde_json::from_slice(&fs::read("answers/heads.json")?)?;
    let node = Arc::new(NodeOwner::new().await?);
    let mut cache: Option<(Vec<u8>, String)> = None;
    for (stage, index, expected) in [
        ("cold", 0, Some("192.0.2.10")),
        ("hot", 0, Some("192.0.2.10")),
        ("stale", 1, None),
        ("replay", 1, None),
        ("refresh", 1, Some("192.0.2.56")),
        ("warm", 1, Some("192.0.2.56")),
    ] {
        let [parent, child] = &views[index];
        let key = serde_json::to_vec(&(NAME, "A", parent, child))?;
        if let Some((saved, value)) = &cache {
            if *saved == key
                && parent.height < parent.expiry_height
                && child.height < child.expiry_height
            {
                ensure!(Some(value.as_str()) == expected);
                println!("{stage} H{} cache {value} reads=0", child.height);
                continue;
            }
        }
        cache = None;
        let file = if stage == "replay" { "cold" } else { stage };
        let body: Value = serde_json::from_slice(&fs::read(format!("answers/{file}.json"))?)?;
        ensure!(body["type"] == "freeform" && body.get("result").is_some());
        if body["result"].is_null() {
            ensure!(stage == "stale");
            println!("{stage} H{} evidence_unavailable reads=1", child.height);
            continue;
        }
        let evidence = serde_json::to_vec(&Request::VerifyLeasedZone {
            name: NAME.into(),
            kind: "A".into(),
            parent: parent.clone(),
            child: Some(child.clone()),
            proof: serde_json::from_value(body["result"]["proof"].clone())?,
        })?;
        let resolver = HostResolver::new(
            node.clone(),
            [Query {
                name: NAME.into(),
                parent: parent.clone(),
                child: child.clone(),
                evidence,
            }],
        )?;
        let result = resolver.lookup_a(NAME).await;
        if stage == "replay" {
            let err = result
                .err()
                .ok_or_else(|| anyhow::anyhow!("accepted old Zone"))?;
            ensure!(
                err.to_string().contains("invalid leased Zone record proof"),
                "{err}"
            );
            println!("replay H{} Hosted rejected: {err}", child.height);
            continue;
        }
        let record = result?;
        let value = record.address().to_string();
        ensure!(body["result"]["value"] == value && expected == Some(value.as_str()));
        println!(
            "{stage} H{} Hosted {value} reads=1 evidence={}B",
            child.height,
            record.evidence().len()
        );
        cache = Some((key, value));
    }
    let lease: Value = serde_json::from_slice(&fs::read("answers/lease.json")?)?;
    ensure!(lease == serde_json::json!({"type":"output-list","outputs":[]}));
    println!("Lease output-list empty, static replay only");
    Ok(())
}
