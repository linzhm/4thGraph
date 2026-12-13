// Compile the exact local Launcher router without linking the outbound HTTP host.
#[path = "../../../target/namespace-app/mos/rust/services/wasi-http/src/app_http.rs"]
mod app_http;
use anyhow::{Result, anyhow, ensure};
use app_http::{AppMount, Resource};
use mos_kernel::{
    plan9::{context::ResourceContext, local::LocalFdOps, operation::OperationContext},
    plan9_dev::{Dev, DeviceProviders, OpenFlags, OpenMode},
};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{fs, rc::Rc};
use namespace_reference::leased_zone::{Head, Lookup, Proof, verify};

const APPS: [AppMount; 1] = [AppMount {
    prefix: "/apps/namespace/",
    operations: &["resolve"],
}];

struct Resolver {
    context: ResourceContext,
    heads: (Head, Head),
    _root: tempfile::TempDir,
}
impl Resolver {
    async fn new() -> Result<Self> {
        let root = tempfile::tempdir()?;
        let path = root.path().join("api.pay.mo.A");
        fs::write(&path, include_bytes!("../proof.json"))?;
        let mut permissions = fs::metadata(&path)?.permissions();
        permissions.set_readonly(true);
        fs::set_permissions(&path, permissions)?;
        let channel = mos_host_fs::HostDev::new(root.path())?.attach("").await?;
        let providers = DeviceProviders::new([]).map_err(|e| anyhow!("{e:?}"))?;
        let context = ResourceContext::new(channel, 4, providers, &OperationContext::new(None))
            .await
            .map_err(|e| anyhow!("{e:?}"))?;
        Ok(Self {
            context,
            heads: serde_json::from_slice(include_bytes!("../heads.json"))?,
            _root: root,
        })
    }

    async fn resolve(&self, request: &[u8]) -> Result<Value> {
        let query: Value = serde_json::from_slice(request)?;
        ensure!(query == json!({"name":"api.pay.mo","kind":"A"}));
        let op = OperationContext::new(None);
        let files = self.context.descriptors();
        let fd = files
            .open_file(
                self.context.namespace(),
                self.context.names(),
                "/api.pay.mo.A",
                OpenMode::Read,
                OpenFlags::default(),
                &op,
            )
            .await
            .map_err(|e| anyhow!("{e:?}"))?;
        let read = async {
            let mut data = Vec::new();
            loop {
                let chunk = files
                    .read_fd(fd, 4096, &op)
                    .await
                    .map_err(|e| anyhow!("{e:?}"))?;
                if chunk.is_empty() {
                    break;
                }
                ensure!(data.len() + chunk.len() <= 16384);
                data.extend(chunk);
            }
            Ok::<Proof, anyhow::Error>(serde_json::from_slice(&data)?)
        }
        .await;
        files.close(fd).map_err(|e| anyhow!("{e:?}"))?;
        let proof = read?;
        let Lookup::Record { authority, value } = verify(
            &self.heads.0,
            Some(&self.heads.1),
            "api.pay.mo",
            "A",
            &proof,
        )
        .map_err(anyhow::Error::msg)?
        else {
            return Err(anyhow!("no verified record"));
        };
        ensure!(authority == &self.heads.1);
        // Carry the exact bytes accepted by the ordinary YNS verifier. A consumer
        // must compare the query and both heads with its own approved inputs.
        let evidence = serde_json::to_string(&namespace_reference::Request::VerifyLeasedZone {
            parent: self.heads.0.clone(),
            child: Some(self.heads.1.clone()),
            name: "api.pay.mo".into(),
            kind: "A".into(),
            proof: Box::new(proof.clone()),
        })?;
        let digest = format!("{:x}", Sha256::digest(evidence.as_bytes()));
        Ok(json!({
            "name": "api.pay.mo", "kind": "A", "value": value,
            "scope": "synthetic_leased_zone", "height": authority.height,
            "zone_root": authority.zone_root, "resolution": "verified",
            "address_evidence": {"sha256": digest, "request_utf8": evidence},
            "expected_peer": null, "peer_authentication": "unverified",
            "connection": "unavailable"
        }))
    }
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<()> {
    let resolver = Rc::new(Resolver::new().await?);
    app_http::serve(0, &APPS, move |_, resource| {
        let resolver = resolver.clone();
        async move {
            match resource {
                Resource::Asset("index.html") => Ok(include_str!("../index.html").into()),
                Resource::Asset("app.js") => Ok(include_str!("../app.js").into()),
                Resource::Asset("style.css") => Ok(include_str!("../style.css").into()),
                Resource::Action("resolve", body) => {
                    Ok(serde_json::to_vec(&resolver.resolve(&body).await?)?.into())
                }
                _ => Err(anyhow!("unavailable")),
            }
        }
    })
    .await
}
