// Loopback lookup or offline SDK response replay. Only the test selects heads.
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
    let origin = std::env::var("NS_LOOPBACK").ok();
    let second = std::env::var("NS_SECOND").ok();
    let mut verified_current = None;
    let mut prior = None;
    let sync = |stage: &str| -> anyhow::Result<()> {
        if origin.is_some() {
            let mut command = String::new();
            std::io::stdin().read_line(&mut command)?;
            ensure!(command.trim() == stage);
        }
        Ok(())
    };
    let fetch = |stage: &str, parent: &Head, operation: &str| -> anyhow::Result<Value> {
        if let Some(url) = if stage == "compare" || stage == "secondary" {
            &second
        } else {
            &origin
        } {
            let port = url
                .strip_prefix("http://127.0.0.1:")
                .ok_or_else(|| anyhow::anyhow!("loopback required"))?
                .parse::<u16>()?;
            let question = serde_json::json!({"service":"ls_namespace","query":{"name":NAME,"kind":"A","operation":operation,"target":parent.target,"height":parent.height}});
            let response = std::process::Command::new("curl")
                .args([
                    "-q",
                    "--noproxy",
                    "*",
                    "--max-time",
                    "5",
                    "--max-filesize",
                    "65536",
                    "--fail",
                    "--silent",
                    "--show-error",
                    "-H",
                    "Content-Type: application/json",
                    "--data-binary",
                    &question.to_string(),
                    &format!("http://127.0.0.1:{port}/lookup"),
                ])
                .output()?;
            ensure!(
                response.status.success(),
                "lookup failed: {}",
                String::from_utf8_lossy(&response.stderr)
            );
            let body: Value = serde_json::from_slice(&response.stdout)?;
            if operation == "record" {
                ensure!(body["type"] == "freeform" && body.get("result").is_some());
            }
            return Ok(body);
        }
        Ok(serde_json::from_slice(&fs::read(format!(
            "answers/{stage}.json"
        ))?)?)
    };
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
        ("recover", 1, Some("192.0.2.56")),
        ("compare", 1, Some("192.0.2.56")),
    ] {
        if matches!(stage, "recover" | "compare") {
            if second.is_none() {
                continue;
            }
            // Force independent post-recovery audits without the client cache.
            cache = None;
        }
        sync(stage)?;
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
        let body: Value = if stage == "replay" {
            prior.take().unwrap()
        } else {
            let first = fetch(stage, parent, "record")?;
            if stage == "refresh" && second.is_some() {
                ensure!(
                    first["result"].is_null(),
                    "expected A to lack current evidence"
                );
                fetch("secondary", parent, "record")?
            } else {
                first
            }
        };
        if stage == "cold" {
            prior = Some(body.clone());
        }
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
        if index == 1 && second.is_some() {
            let original: Value = serde_json::from_slice(&fs::read("answers/proof.json")?)?;
            ensure!(body["result"]["proof"] == original);
            let digest = record.evidence_sha256();
            if let Some(saved) = verified_current {
                ensure!(digest == saved);
            }
            verified_current = Some(digest);
        }
        let reads = if stage == "refresh" && second.is_some() {
            2
        } else {
            1
        };
        println!(
            "{stage} H{} Hosted {value} reads={reads} evidence={}B",
            child.height,
            record.evidence().len()
        );
        cache = Some((key, value));
    }
    sync("lease")?;
    let lease = fetch("lease", &views[1][0], "lease")?;
    ensure!(lease == serde_json::json!({"type":"output-list","outputs":[]}));
    println!("Lease output-list empty, static views only");
    Ok(())
}
