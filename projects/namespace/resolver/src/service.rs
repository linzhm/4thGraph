//! Off-chain receipts for a query answered at a caller-selected checkpoint.

use crate::proof::{self, Proof, RecordKey};
use crate::types::{commit, public_key, verify_authorization, Checkpoint, Id, Result, MAX_MONEY};
use serde::{Deserialize, Serialize};

#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct QueryRequest {
    pub checkpoint: Checkpoint,
    pub label: String,
    pub query: Option<RecordKey>,
    pub nonce: Id,
    pub provider: String,
    pub consumer: String,
    pub fee_satoshis: u64,
}

#[derive(Debug, Serialize)]
pub struct PreparedQuery {
    pub request_id: Id,
    pub proof_digest: Id,
    pub result_digest: Id,
    pub provider_digest: Id,
    pub consumer_digest: Option<Id>,
}

#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct QuerySignatures {
    pub provider: String,
    pub consumer: String,
}

#[derive(Debug, Serialize)]
pub struct VerifiedQuery {
    pub request_id: Id,
    pub provider: String,
    pub fee_satoshis: u64,
    pub provider_digest: Id,
    pub result_digest: Id,
    pub proof_digest: Id,
}

pub fn prepare(
    request: &QueryRequest,
    proof: &Proof,
    delivery_signature: Option<&str>,
) -> Result<PreparedQuery> {
    public_key(&request.provider)?;
    public_key(&request.consumer)?;
    if request.provider == request.consumer {
        return Err("service provider and consumer must use distinct keys".into());
    }
    if request.fee_satoshis > MAX_MONEY {
        return Err("query fee exceeds the money limit".into());
    }
    let result = proof::verify(
        request.checkpoint,
        &request.label,
        request.query.as_ref(),
        proof,
    )?;
    let request_id = commit(
        "yns/reference/v1/query",
        &(
            request.checkpoint,
            &request.label,
            &request.query,
            request.nonce,
            &request.consumer,
        ),
    );
    let proof_digest = commit("yns/reference/v1/query-proof", proof);
    let result_digest = commit("yns/reference/v1/query-result", &result);
    let provider_digest = commit(
        "yns/reference/v1/query-delivery",
        &(
            request_id,
            &request.provider,
            request.fee_satoshis,
            proof_digest,
            result_digest,
        ),
    );
    let consumer_digest = delivery_signature
        .map(|signature| -> Result<Id> {
            verify_authorization(&request.provider, signature, provider_digest)
                .map_err(|_| "provider delivery signature failed".to_string())?;
            Ok(commit(
                "yns/reference/v1/query-acceptance",
                &(provider_digest, signature),
            ))
        })
        .transpose()?;
    Ok(PreparedQuery {
        request_id,
        proof_digest,
        result_digest,
        provider_digest,
        consumer_digest,
    })
}

pub fn verify(
    request: &QueryRequest,
    proof: &Proof,
    signatures: &QuerySignatures,
) -> Result<VerifiedQuery> {
    let prepared = prepare(request, proof, Some(&signatures.provider))?;
    let consumer_digest = prepared
        .consumer_digest
        .ok_or("consumer digest was not prepared")?;
    verify_authorization(&request.consumer, &signatures.consumer, consumer_digest)
        .map_err(|_| "consumer acceptance signature failed".to_string())?;
    Ok(VerifiedQuery {
        request_id: prepared.request_id,
        provider: request.provider.clone(),
        fee_satoshis: request.fee_satoshis,
        provider_digest: prepared.provider_digest,
        result_digest: prepared.result_digest,
        proof_digest: prepared.proof_digest,
    })
}
