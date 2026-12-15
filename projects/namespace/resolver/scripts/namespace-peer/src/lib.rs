//! In-process Namespace consumer for a trusted host. No transport or peer material.
use sha2::{Digest, Sha256};
use std::future::Future;
use namespace_reference::{
    Request,
    leased_zone::{Head, Lookup, verify},
};

#[derive(Debug, PartialEq, Eq)]
pub enum Observation {
    ResolvedOnly,
    EndpointMatchedAtObservation,
}

/// The host constructs this only for the independently selected application
/// relationship. Its one-shot callback must ask the current owner, with a
/// bounded wait. A missing owner or failed reply yields None.
pub struct Selection<F> {
    pub name: String,
    pub address_evidence_sha256: [u8; 32],
    pub observe: F,
}

/// Consume the exact request_utf8 bytes from the address evidence. The name
/// and accepted heads are local inputs, never inferred from the response.
/// No match result can authorize a route, a later session or a capability.
pub async fn resolve<F, R>(
    name: &str,
    parent: &Head,
    child: &Head,
    evidence: &[u8],
    selected: Option<Selection<F>>,
) -> Result<(String, Observation), String>
where
    F: FnOnce() -> R,
    R: Future<Output = Option<bool>>,
{
    let Request::VerifyLeasedZone {
        parent: claimed_parent,
        child: Some(claimed_child),
        name: claimed_name,
        kind,
        proof,
    } = serde_json::from_slice(evidence).map_err(|_| "invalid YNS request")?
    else {
        return Err("expected delegated record evidence".into());
    };
    if &claimed_parent != parent || &claimed_child != child || name != claimed_name || kind != "A" {
        return Err("query or approved heads differ".into());
    }
    let (authority, value) = match verify(parent, Some(child), name, "A", &proof)? {
        Lookup::Record { authority, value } => (authority, value),
        Lookup::Expired { expiry, .. } => return Err(format!("lease expired at height {expiry}")),
        _ => return Err("no verified address record".into()),
    };
    if authority != child {
        return Err("unexpected authority".into());
    }
    let digest: [u8; 32] = Sha256::digest(evidence).into();
    let status = match selected {
        Some(selection)
            if selection.name == name && selection.address_evidence_sha256 == digest =>
        {
            match (selection.observe)().await {
                Some(true) => Observation::EndpointMatchedAtObservation,
                _ => Observation::ResolvedOnly,
            }
        }
        _ => Observation::ResolvedOnly,
    };
    Ok((value.to_owned(), status))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::future::{Ready, ready};

    #[tokio::test]
    async fn synthetic_scoped_reply() {
        let (parent, child): (Head, Head) =
            serde_json::from_str(include_str!("../../namespace-app/heads.json")).unwrap();
        let name = "api.pay.mo";
        let evidence = serde_json::to_vec(&Request::VerifyLeasedZone {
            parent: parent.clone(),
            child: Some(child.clone()),
            name: name.into(),
            kind: "A".into(),
            proof: serde_json::from_str(include_str!("../../namespace-app/proof.json")).unwrap(),
        })
        .unwrap();
        let digest: [u8; 32] = Sha256::digest(&evidence).into();
        assert_eq!(
            String::from(namespace_reference::types::Id(digest)),
            "d456aae775bed4f9263f32719ed8a4e41530dce5362333178fa863e77f238775"
        );
        let unbound =
            resolve::<fn() -> Ready<Option<bool>>, _>(name, &parent, &child, &evidence, None)
                .await
                .unwrap();
        assert_eq!(unbound, ("192.0.2.56".into(), Observation::ResolvedOnly));
        let unrelated = Selection {
            name: name.into(),
            address_evidence_sha256: [0; 32],
            observe: || -> Ready<Option<bool>> { panic!("unselected observation") },
        };
        assert_eq!(
            resolve(name, &parent, &child, &evidence, Some(unrelated))
                .await
                .unwrap(),
            unbound
        );
        for (reply, expected) in [
            (None, Observation::ResolvedOnly),
            (Some(false), Observation::ResolvedOnly),
            (Some(true), Observation::EndpointMatchedAtObservation),
        ] {
            let fixture = Selection {
                name: name.into(),
                address_evidence_sha256: digest,
                observe: move || ready(reply),
            };
            assert_eq!(
                resolve(name, &parent, &child, &evidence, Some(fixture))
                    .await
                    .unwrap(),
                ("192.0.2.56".into(), expected)
            );
        }
    }
}
