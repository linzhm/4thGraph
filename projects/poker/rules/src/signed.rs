use std::collections::BTreeSet;

use k256::ecdsa::{Signature, VerifyingKey, signature::Verifier};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::{
    Action, DefaultAmounts, Ledger, MAX_EVENTS, Payment, RULES_PROFILE, Seat, State, Terms,
};

#[derive(Clone, Copy, Debug, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Network {
    Mainnet,
    Testnet,
    Stn,
    Regtest,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FundingOutpoint {
    pub txid: String,
    pub vout: u32,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Participant {
    pub identity_key: String,
    pub payout_script: String,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HandTerms {
    pub profile: String,
    pub network: Network,
    pub table_id: String,
    pub hand_nonce: String,
    pub funding: FundingOutpoint,
    pub proof_profile: String,
    pub settlement_policy: String,
    pub roster: Vec<Participant>,
    pub terms: Terms,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ActionEnvelope {
    pub hand_id: String,
    pub previous: String,
    pub seq: u32,
    pub seat: Option<Seat>,
    #[serde(rename = "move")]
    pub move_: Action,
    pub evidence_id: Option<String>,
    pub signature: Option<String>,
}

impl ActionEnvelope {
    /// Canonical bytes for external signing with ECDSA/SHA-256.
    pub fn signing_bytes(&self) -> Vec<u8> {
        let mut message = b"mosaic-poker-signed-action-v1\0".to_vec();
        message.extend(json(&(
            &self.hand_id,
            &self.previous,
            self.seq,
            self.seat,
            &self.move_,
            &self.evidence_id,
        )));
        message
    }
}

/// Trusted verifier input, created only after hand, state, action and signature checks.
pub struct EvidenceRequest<'a> {
    pub terms: &'a HandTerms,
    pub state: &'a State,
    pub action: &'a ActionEnvelope,
    pub evidence_id: [u8; 32],
}

/// Implementations verify the required material for the exact hand and current state.
/// Do not accept user assertions, clock readings or bare commitments as verified facts.
pub trait EvidenceVerifier {
    fn verify(&self, request: EvidenceRequest<'_>) -> Result<(), String>;
}

pub struct RejectExternalEvidence;

impl EvidenceVerifier for RejectExternalEvidence {
    fn verify(&self, _: EvidenceRequest<'_>) -> Result<(), String> {
        Err("action requires an external evidence verifier".into())
    }
}

#[derive(Debug, Serialize)]
pub struct Step {
    pub previous: String,
    pub event_hex: String,
    pub state_hash: String,
    pub state: State,
    pub ledger: Ledger,
    pub paid_now: Vec<Payment>,
    pub default: Option<DefaultAmounts>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SignedReplay {
    pub hand: HandTerms,
    pub events: Vec<ActionEnvelope>,
}

#[derive(Debug, Serialize)]
pub struct Replay {
    pub profile: &'static str,
    pub hand_id: String,
    pub initial_hash: String,
    pub initial: State,
    pub steps: Vec<Step>,
}

pub struct SignedHand {
    terms: HandTerms,
    hand_id: String,
    keys: Vec<VerifyingKey>,
    state: State,
    state_hash: String,
    initial_value: u64,
}

impl SignedHand {
    pub fn open(terms: HandTerms) -> Result<Self, String> {
        let state = State::open(&terms.terms)?;
        if terms.profile != RULES_PROFILE
            || terms.roster.len() != state.seats.len()
            || !identifier(&terms.proof_profile)
            || !identifier(&terms.settlement_policy)
        {
            return Err(
                "invalid signed rules profile, proof profile, settlement policy or roster".into(),
            );
        }
        decode::<32>(&terms.table_id)?;
        decode::<32>(&terms.hand_nonce)?;
        let funding = decode::<32>(&terms.funding.txid)?;
        if funding == [0; 32] {
            return Err("funding outpoint cannot use a placeholder txid".into());
        }
        let mut identities = BTreeSet::new();
        let mut keys = Vec::with_capacity(terms.roster.len());
        for participant in &terms.roster {
            let key = decode::<33>(&participant.identity_key)?;
            let verifying =
                VerifyingKey::from_sec1_bytes(&key).map_err(|_| "invalid seat identity key")?;
            if !identities.insert(key) {
                return Err("duplicate seat identity key".into());
            }
            let script = &participant.payout_script;
            if script.is_empty()
                || script.len() > 20_000
                || script.len() % 2 != 0
                || !lower_hex(script)
            {
                return Err("invalid payout script encoding".into());
            }
            keys.push(verifying);
        }
        let hand_id = digest(b"mosaic-poker-signed-hand-v1", &terms);
        let state_hash = digest(b"mosaic-poker-signed-state-v1", &(&hand_id, &state));
        let initial_value = state.ledger().total();
        Ok(Self {
            terms,
            hand_id,
            keys,
            state,
            state_hash,
            initial_value,
        })
    }

    pub fn hand_id(&self) -> &str {
        &self.hand_id
    }

    pub fn state_hash(&self) -> &str {
        &self.state_hash
    }

    pub fn state(&self) -> &State {
        &self.state
    }

    /// Construct an unsigned envelope. The signer is external to the rules engine.
    pub fn next_action(
        &self,
        seat: Option<Seat>,
        move_: Action,
        evidence_id: Option<String>,
    ) -> Result<ActionEnvelope, String> {
        Ok(ActionEnvelope {
            hand_id: self.hand_id.clone(),
            previous: self.state_hash.clone(),
            seq: self
                .state
                .seq
                .checked_add(1)
                .ok_or("action sequence exhausted")?,
            seat,
            move_,
            evidence_id,
            signature: None,
        })
    }

    /// Verify and advance one action. Failures leave the state and payout history intact.
    pub fn apply(
        &mut self,
        action: &ActionEnvelope,
        verifier: &dyn EvidenceVerifier,
    ) -> Result<Step, String> {
        if action.hand_id != self.hand_id
            || action.previous != self.state_hash
            || self.state.seq.checked_add(1) != Some(action.seq)
        {
            return Err("foreign hand, stale, duplicate, or out-of-order action".into());
        }

        let mut state = self.state.clone();
        let mut paid_now = vec![Payment::default(); state.seats.len()];
        let default = state.apply(&self.terms.terms, action.seat, &action.move_, &mut paid_now)?;
        let message = action.signing_bytes();
        match action.move_ {
            Action::Default | Action::Settle => {
                if action.signature.is_some() {
                    return Err("protocol transition does not take a player signature".into());
                }
            }
            _ => {
                let seat = action.seat.ok_or("missing signer seat")?;
                let compact = decode::<64>(
                    action
                        .signature
                        .as_deref()
                        .ok_or("missing action signature")?,
                )?;
                let signature =
                    Signature::from_slice(&compact).map_err(|_| "invalid action signature")?;
                self.keys[usize::from(seat)]
                    .verify(&message, &signature)
                    .map_err(|_| "invalid or noncanonical action signature")?;
            }
        }
        if requires_evidence(&action.move_) {
            let evidence_id = decode::<32>(
                action
                    .evidence_id
                    .as_deref()
                    .ok_or("missing evidence commitment")?,
            )?;
            verifier.verify(EvidenceRequest {
                terms: &self.terms,
                state: &self.state,
                action,
                evidence_id,
            })?;
        } else if action.evidence_id.is_some() {
            return Err("unexpected evidence commitment".into());
        }

        state.seq = action.seq;
        state.paid_total += paid_now.iter().map(|payment| payment.total()).sum::<u64>();
        let ledger = state.ledger();
        if ledger.total() != self.initial_value {
            return Err("money conservation failure".into());
        }
        let state_hash = digest(
            b"mosaic-poker-signed-state-v1",
            &(&message, &state, &paid_now),
        );
        let previous = std::mem::replace(&mut self.state_hash, state_hash.clone());
        self.state = state.clone();
        Ok(Step {
            previous,
            event_hex: hex(&message),
            state_hash,
            state,
            ledger,
            paid_now,
            default,
        })
    }
}

pub fn replay(input: &SignedReplay, verifier: &dyn EvidenceVerifier) -> Result<Replay, String> {
    if input.events.len() > MAX_EVENTS {
        return Err("event count exceeds limit".into());
    }
    let mut hand = SignedHand::open(input.hand.clone())?;
    let initial = hand.state().clone();
    let initial_hash = hand.state_hash().to_owned();
    let steps = input
        .events
        .iter()
        .map(|action| {
            hand.apply(action, verifier)
                .map_err(|error| format!("event {}: {error}", action.seq))
        })
        .collect::<Result<_, _>>()?;
    Ok(Replay {
        profile: RULES_PROFILE,
        hand_id: hand.hand_id,
        initial_hash,
        initial,
        steps,
    })
}

fn requires_evidence(action: &Action) -> bool {
    match action {
        Action::FoldAndRelease { slots } => !slots.is_empty(),
        Action::Default | Action::RevealBoard { .. } | Action::Show { .. } => true,
        _ => false,
    }
}

fn identifier(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= 64
        && value
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || b"._-".contains(&byte))
}

fn lower_hex(value: &str) -> bool {
    value
        .bytes()
        .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
}

fn decode<const N: usize>(value: &str) -> Result<[u8; N], &'static str> {
    if value.len() != N * 2 || !lower_hex(value) {
        return Err("invalid fixed-width lowercase hex encoding");
    }
    let mut decoded = [0; N];
    for (index, byte) in decoded.iter_mut().enumerate() {
        *byte =
            u8::from_str_radix(&value[index * 2..index * 2 + 2], 16).expect("validated ASCII hex");
    }
    Ok(decoded)
}

fn json(value: &impl Serialize) -> Vec<u8> {
    serde_json::to_vec(value).expect("serializable rule schema")
}

fn digest(domain: &[u8], value: &impl Serialize) -> String {
    let mut state = Sha256::new();
    state.update(domain);
    state.update([0]);
    state.update(json(value));
    hex(&state.finalize())
}

fn hex(bytes: &[u8]) -> String {
    const ALPHABET: &[u8; 16] = b"0123456789abcdef";
    let mut output = String::with_capacity(bytes.len() * 2);
    for &byte in bytes {
        output.push(char::from(ALPHABET[usize::from(byte >> 4)]));
        output.push(char::from(ALPHABET[usize::from(byte & 15)]));
    }
    output
}
