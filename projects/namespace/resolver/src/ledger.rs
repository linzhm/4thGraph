use crate::types::*;
use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone)]
pub struct Ledger {
    pub policy: Policy,
    pub namespace: Id,
    pub block: Id,
    pub height: u32,
    pub heads: BTreeMap<String, Outpoint>,
    outputs: BTreeMap<Outpoint, Output>,
    transactions: BTreeSet<Id>,
}

impl Ledger {
    fn new(policy: Policy) -> Result<Self> {
        if policy.network != "reference"
            || policy.opens <= policy.anchor_height
            || policy.term == 0
            || policy.renewal_window == 0
            || policy.renewal_window >= policy.term
            || policy.prices.len() < 2
            || policy.prices[0].delay != 0
        {
            return Err("invalid reference policy or auction schedule".into());
        }
        public_key(&policy.recipient)?;
        if policy
            .prices
            .iter()
            .any(|tier| tier.satoshis == 0 || tier.satoshis > MAX_MONEY)
            || policy
                .prices
                .windows(2)
                .any(|tier| tier[0].delay >= tier[1].delay || tier[0].satoshis <= tier[1].satoshis)
            || policy
                .opens
                .checked_add(policy.prices.last().unwrap().delay)
                .is_none()
        {
            return Err("price schedule must strictly descend with increasing heights".into());
        }
        let mut heads = BTreeMap::new();
        let mut outputs = BTreeMap::new();
        amount_sum(policy.initial.iter().map(|entry| &entry.output))?;
        for entry in &policy.initial {
            validate_output(&entry.output)?;
            match &entry.output {
                Output::Free { label, .. } => {
                    if heads.insert(label.clone(), entry.outpoint).is_some() {
                        return Err("duplicate initial name".into());
                    }
                }
                Output::Lease { .. } => return Err("initial names must be unallocated".into()),
                Output::Coin { .. } => {}
            }
            if outputs
                .insert(entry.outpoint, entry.output.clone())
                .is_some()
            {
                return Err("duplicate initial outpoint".into());
            }
        }
        Ok(Self {
            namespace: policy.root(),
            block: policy.anchor,
            height: policy.anchor_height,
            policy,
            heads,
            outputs,
            transactions: BTreeSet::new(),
        })
    }

    pub fn replay(policy: Policy, blocks: &[Block], target: Id) -> Result<Self> {
        Self::new(policy)?.advance(blocks, target)
    }

    // Consume staged state so failed application cannot expose partial results.
    pub(crate) fn advance(mut self, blocks: &[Block], target: Id) -> Result<Self> {
        for block in blocks {
            if block.previous != self.block || Some(block.height) != self.height.checked_add(1) {
                return Err("blocks do not form a contiguous reference view".into());
            }
            for (index, tx) in block.transactions.iter().enumerate() {
                self.apply(block.height, tx).map_err(|error| {
                    format!("block {}, transaction {}: {error}", block.height, index)
                })?;
            }
            self.block = block.id(self.namespace);
            self.height = block.height;
        }
        if self.block != target {
            return Err("reference blocks do not match the selected target".into());
        }
        Ok(self)
    }

    pub fn entry(&self, label: &str) -> Option<Entry> {
        let outpoint = *self.heads.get(label)?;
        let output = self.outputs[&outpoint].clone();
        Some(Entry { outpoint, output })
    }

    pub fn prepare(&self, body: &Body) -> Result<(u32, Id, BTreeSet<&str>)> {
        let height = self.height.checked_add(1).ok_or("height overflow")?;
        let keys = self.check_body(height, body)?;
        Ok((
            height,
            Transaction::signing_digest(self.namespace, body),
            keys,
        ))
    }

    fn check_body(&self, height: u32, body: &Body) -> Result<BTreeSet<&str>> {
        if body.inputs.is_empty()
            || body.outputs.is_empty()
            || u32::try_from(body.outputs.len()).is_err()
        {
            return Err("expected a nonempty, bounded transaction".into());
        }
        let mut unique = BTreeSet::new();
        let mut inputs = Vec::with_capacity(body.inputs.len());
        for input in &body.inputs {
            if !unique.insert(input) {
                return Err("duplicate input outpoint".into());
            }
            inputs.push(
                self.outputs
                    .get(input)
                    .ok_or("input missing or already spent")?,
            );
        }
        for output in &body.outputs {
            validate_output(output)?;
        }
        if amount_sum(body.outputs.iter())? > amount_sum(inputs.iter().copied())? {
            return Err("outputs exceed available funds".into());
        }
        let mut required = BTreeSet::new();
        for input in &inputs {
            if let Output::Coin { owner, .. } = input {
                required.insert(owner.as_str());
            }
        }
        match body.operation {
            Operation::SpendCoins => {
                if inputs.iter().any(|input| input.label().is_some())
                    || body.outputs.iter().any(|output| output.label().is_some())
                {
                    return Err("coin spending cannot change name state".into());
                }
            }
            _ => {
                if inputs[1..].iter().any(|input| input.label().is_some())
                    || body.outputs[1..]
                        .iter()
                        .any(|output| output.label().is_some())
                {
                    return Err("one name input and successor are required".into());
                }
                let label = inputs[0].label().ok_or("first input is not a name state")?;
                if self.heads.get(label) != body.inputs.first() {
                    return Err("input is not the authentic name head".into());
                }
                self.validate_transition(height, inputs[0], body, &mut required)?;
            }
        }
        Ok(required)
    }

    fn apply(&mut self, height: u32, tx: &Transaction) -> Result<()> {
        let body = &tx.body;
        let id = tx.id(self.namespace);
        if self.transactions.contains(&id) {
            return Err("duplicate transaction identifier".into());
        }
        verify_signatures(self.namespace, tx, &self.check_body(height, body)?)?;
        for (vout, _) in body.outputs.iter().enumerate() {
            if self.outputs.contains_key(&Outpoint {
                txid: id,
                vout: vout as u32,
            }) {
                return Err("new outpoint collides with an existing output".into());
            }
        }
        for input in &body.inputs {
            self.outputs.remove(input);
        }
        for (vout, output) in body.outputs.iter().enumerate() {
            let outpoint = Outpoint {
                txid: id,
                vout: vout as u32,
            };
            if let Some(label) = output.label() {
                self.heads.insert(label.into(), outpoint);
            }
            self.outputs.insert(outpoint, output.clone());
        }
        self.transactions.insert(id);
        Ok(())
    }

    fn validate_transition<'a>(
        &self,
        height: u32,
        previous: &'a Output,
        body: &Body,
        required: &mut BTreeSet<&'a str>,
    ) -> Result<()> {
        let Output::Lease {
            label,
            generation,
            owner,
            expiry,
            zone,
            ..
        } = &body.outputs[0]
        else {
            return Err("first output must be the name lease".into());
        };
        if previous.label() != Some(label) || previous.amount() != body.outputs[0].amount() {
            return Err("name and control value must follow the actual input".into());
        }
        if let Operation::Claim { tier, start } = body.operation {
            let (next_generation, opens) = match previous {
                Output::Free { .. } => (1, self.policy.opens),
                Output::Lease {
                    generation, expiry, ..
                } => (
                    generation.checked_add(1).ok_or("generation overflow")?,
                    expiry
                        .checked_add(self.policy.reclaim_delay)
                        .ok_or("reclaim height overflow")?,
                ),
                Output::Coin { .. } => return Err("claim requires a name input".into()),
            };
            let price = self
                .policy
                .prices
                .get(tier as usize)
                .ok_or("unknown price tier")?;
            let unlocked = opens
                .checked_add(price.delay)
                .ok_or("price height overflow")?;
            if generation != &next_generation
                || start < unlocked
                || height < start
                || height >= *expiry
                || start.checked_add(self.policy.term) != Some(*expiry)
            {
                return Err(
                    "claim has an invalid generation, price height or initial lease".into(),
                );
            }
            return require_payment(body, &self.policy.recipient, price.satoshis);
        }

        let Output::Lease {
            generation: old_generation,
            owner: old_owner,
            expiry: old_expiry,
            zone: old_zone,
            ..
        } = previous
        else {
            return Err("operation requires a live lease".into());
        };
        if height >= *old_expiry || generation != old_generation {
            return Err("operation requires the active generation".into());
        }
        required.insert(old_owner);
        match body.operation {
            Operation::Renew => {
                if owner != old_owner
                    || zone != old_zone
                    || height < old_expiry.saturating_sub(self.policy.renewal_window)
                    || old_expiry.checked_add(self.policy.term) != Some(*expiry)
                {
                    return Err("renewal changed protected fields or is outside its window".into());
                }
                require_payment(body, &self.policy.recipient, self.policy.renewal_fee())
            }
            Operation::Update if owner == old_owner && expiry == old_expiry => Ok(()),
            Operation::Transfer { price }
                if owner != old_owner && expiry == old_expiry && zone == old_zone =>
            {
                if price == 0 {
                    Ok(())
                } else {
                    require_payment(body, old_owner, price)
                }
            }
            _ => Err("operation changed protected fields".into()),
        }
    }
}

fn validate_output(output: &Output) -> Result<()> {
    if output.amount() == 0 || output.amount() > MAX_MONEY {
        return Err("output amount out of range".into());
    }
    if let Some(label) = output.label() {
        if !is_label(label) {
            return Err("invalid canonical root label".into());
        }
    }
    if let Output::Coin { owner, .. } | Output::Lease { owner, .. } = output {
        public_key(owner)?;
    }
    Ok(())
}

fn amount_sum<'a>(mut outputs: impl Iterator<Item = &'a Output>) -> Result<u64> {
    outputs.try_fold(0u64, |sum, output| {
        sum.checked_add(output.amount())
            .filter(|value| *value <= MAX_MONEY)
            .ok_or_else(|| "amount sum out of range".into())
    })
}

fn require_payment(body: &Body, recipient: &str, amount: u64) -> Result<()> {
    match body.outputs.get(1) {
        Some(Output::Coin { owner, satoshis }) if owner == recipient && *satoshis == amount => {
            Ok(())
        }
        _ => Err("required payment output missing or incorrect".into()),
    }
}

fn verify_signatures(namespace: Id, tx: &Transaction, keys: &BTreeSet<&str>) -> Result<()> {
    if tx
        .signatures
        .iter()
        .map(|sig| sig.key.as_str())
        .ne(keys.iter().copied())
    {
        return Err("signature keys do not match the ordered required signers".into());
    }
    let digest = Transaction::signing_digest(namespace, &tx.body);
    for signature in &tx.signatures {
        verify_authorization(&signature.key, &signature.signature, digest)
            .map_err(|reason| format!("invalid transaction authorization: {reason}"))?;
    }
    Ok(())
}
