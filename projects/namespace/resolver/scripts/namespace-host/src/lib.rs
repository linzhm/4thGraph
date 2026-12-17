//! Trusted, cooperative host entry for the Namespace read-only application.
mod current;
pub use current::LeaseEvidence;
use anyhow::{Result, anyhow};
#[cfg(target_os = "linux")]
use mos_kernel::{
    plan9::{
        namespace_api::{BindFlags, BindOrder},
        operation::OperationContext,
    },
    plan9_dev::{Dev, DeviceProviders},
    plan9_envdev::EnvDev,
    plan9_pipe::PipeDev,
};
#[cfg(target_os = "linux")]
use mosaic_hosted_node::{ColdCommand, ColdObservation, NodeOwner};
#[cfg(target_os = "linux")]
use mosaic_services_bootstrap::{
    BootstrapSpec, Mount,
    managed::{Cleanup, ServiceReport, TaskExit},
    required_mount::RequiredMount,
};
use namespace_peer_observation::resolve;
#[cfg(target_os = "linux")]
use namespace_peer_observation::{Observation, Selection};
use namespace_reference::leased_zone::Head;
use sha2::{Digest, Sha256};
#[cfg(target_os = "linux")]
use std::time::Duration;
use std::{collections::BTreeMap, future::Ready, net::Ipv4Addr, sync::Arc};
#[cfg(target_os = "linux")]
use tokio::sync::mpsc;

#[derive(Clone)]
enum Backend {
    LocalSnapshot,
    #[cfg(target_os = "linux")]
    Hosted(Arc<NodeOwner>),
}

pub struct Query {
    pub name: String,
    pub parent: Head,
    pub child: Head,
    pub evidence: Vec<u8>,
}

/// Deployment-scoped snapshot. Unknown names never fall back to system DNS.
pub struct HostResolver {
    backend: Backend,
    entries: BTreeMap<String, Arc<Query>>,
}

/// A verified address component only. No port, peer identity or authority to dial.
pub struct VerifiedA {
    #[cfg(target_os = "linux")]
    backend: Backend,
    query: Arc<Query>,
    address: Ipv4Addr,
}

impl HostResolver {
    /// Only the host provisions the name, approved heads and evidence bytes.
    #[cfg(target_os = "linux")]
    pub fn new(node: Arc<NodeOwner>, inputs: impl IntoIterator<Item = Query>) -> Result<Self> {
        Self::from_inputs(Backend::Hosted(node), inputs)
    }

    /// Explicit in-process read. No mount, peer match or transport capability.
    pub fn local_snapshot(inputs: impl IntoIterator<Item = Query>) -> Result<Self> {
        Self::from_inputs(Backend::LocalSnapshot, inputs)
    }

    fn from_inputs(backend: Backend, inputs: impl IntoIterator<Item = Query>) -> Result<Self> {
        let mut entries = BTreeMap::new();
        for input in inputs {
            anyhow::ensure!(
                entries
                    .insert(input.name.clone(), Arc::new(input))
                    .is_none(),
                "duplicate selected name"
            );
        }
        Ok(Self { backend, entries })
    }

    pub async fn lookup_a(&self, name: &str) -> Result<VerifiedA> {
        let query = self
            .entries
            .get(name)
            .ok_or_else(|| anyhow!("name outside local selection"))?
            .clone();
        let (value, _) = match &self.backend {
            Backend::LocalSnapshot => resolve::<fn() -> Ready<Option<bool>>, _>(
                name,
                &query.parent,
                &query.child,
                &query.evidence,
                None,
            )
            .await
            .map_err(anyhow::Error::msg)?,
            #[cfg(target_os = "linux")]
            Backend::Hosted(node) => launch(node, query.clone(), None).await?,
        };
        Ok(VerifiedA {
            #[cfg(target_os = "linux")]
            backend: self.backend.clone(),
            query,
            address: value.parse()?,
        })
    }
}

impl VerifiedA {
    pub fn name(&self) -> &str {
        &self.query.name
    }
    pub fn address(&self) -> Ipv4Addr {
        self.address
    }
    pub fn authority(&self) -> &Head {
        &self.query.child
    }
    pub fn evidence(&self) -> &[u8] {
        &self.query.evidence
    }
    pub fn evidence_sha256(&self) -> [u8; 32] {
        Sha256::digest(self.evidence()).into()
    }

    /// Observe an independently approved, already held relationship. Never dial.
    #[cfg(target_os = "linux")]
    pub async fn observe_held(&self, live: Held<'_>) -> Result<Observation> {
        let Backend::Hosted(node) = &self.backend else {
            return Ok(Observation::ResolvedOnly);
        };
        if live.selected.name != self.name()
            || live.selected.evidence_sha256 != self.evidence_sha256()
        {
            return Ok(Observation::ResolvedOnly);
        }
        let (_, status) = launch(node, self.query.clone(), Some(live)).await?;
        Ok(status)
    }
}

/// Supplied exclusively by the trusted deployment, never the query or the peer.
pub struct Relationship {
    pub name: String,
    pub evidence_sha256: [u8; 32],
    pub edge: [u8; 32],
    pub pair: [u8; 32],
    pub endpoint: [u8; 33],
}

/// Keep the observation and sender from the same retained Node in the host.
#[cfg(target_os = "linux")]
pub struct Held<'a> {
    pub observation: &'a ColdObservation,
    pub commands: &'a mpsc::Sender<ColdCommand>,
    pub selected: &'a Relationship,
}

/// No relationship means a proof-only mount. A rejected match mount fails
/// assembly; it is never replaced with a file from the host filesystem.
#[cfg(target_os = "linux")]
async fn launch(
    node: &Arc<NodeOwner>,
    query: Arc<Query>,
    held: Option<Held<'_>>,
) -> Result<(String, Observation)> {
    let (source, component, binding) = match held {
        Some(live) => {
            let s = live.selected;
            let peer = live
                .observation
                .authenticated_peer()
                .ok_or_else(|| anyhow!("no open peer"))?;
            let directory = peer.match_directory(live.commands, s.edge, s.pair, s.endpoint)?;
            (
                directory,
                "match",
                Some((s.name.clone(), s.evidence_sha256)),
            )
        }
        None => {
            let directory = EnvDev::with_config(
                "namespace".into(),
                0,
                vec![("evidence".into(), query.evidence.clone())],
            )?
            .attach("c")
            .await?;
            (directory, "evidence", None)
        }
    };
    let required = RequiredMount::new("/", source.clone())?;
    let spec = BootstrapSpec {
        root: PipeDev.attach("").await?,
        max_fds: 4,
        providers: DeviceProviders::new([]).map_err(|_| anyhow!("device configuration"))?,
        operation: OperationContext::new(None),
        fds: vec![],
        mounts: vec![Mount {
            source,
            target: "/".into(),
            flags: BindFlags {
                order: BindOrder::Replace,
                create: false,
            },
        }],
    };
    let mut app = node
        .start_guarded_app(
            spec,
            required,
            &[component],
            move |_, op, file, _| async move {
                let Query {
                    name,
                    parent,
                    child,
                    evidence,
                } = query.as_ref();
                let run = match binding {
                    Some((selected_name, address_evidence_sha256)) => {
                        let selection = Selection {
                            name: selected_name,
                            address_evidence_sha256,
                            observe: move || async move {
                                let data = tokio::time::timeout(
                                    Duration::from_secs(2),
                                    file.read_at(0, 1, &op),
                                )
                                .await
                                .ok()?
                                .ok()?;
                                Some(data.as_slice() == [1])
                            },
                        };
                        resolve(name, parent, child, evidence, Some(selection)).await
                    }
                    None => match file.read_at(0, 16300, &op).await {
                        Ok(data) if &data == evidence => {
                            resolve::<fn() -> Ready<Option<bool>>, _>(
                                name, parent, child, &data, None,
                            )
                            .await
                        }
                        _ => Err("incomplete proof mount".into()),
                    },
                };
                ServiceReport::<_, _, ()> {
                    run,
                    cleanup: Cleanup::NotNeeded,
                }
            },
        )
        .await
        .map_err(|_| anyhow!("required private mount unavailable"))?;
    match app.wait().await {
        Ok(TaskExit::Success(report)) => report.run.map_err(anyhow::Error::msg),
        _ => Err(anyhow!("Namespace entry did not complete")),
    }
}
