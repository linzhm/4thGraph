//! ColorRoot's bounded transaction-graph relation shared by the zkVM and native replay.

use std::collections::{BTreeMap, BTreeSet};

const WITNESS_DOMAIN: &[u8] = b"ColorRoot/lineage-witness/v1\0";
const CLAIM_DOMAIN: &[u8] = b"ColorRoot/confirmed-lineage/v1\0";
const LEGACY_TAG: &[u8] = b"CR\x02";
const BATCH_TAG: &[u8] = b"CR\x03";
const MANAGED_TAG: &[u8] = b"CR\x04";
const IDENTITY_SIZE: usize = 103;
const MANAGED_IDENTITY_SIZE: usize = 136;
const KEY_SIZE: usize = 33;
const VERIFIER_SLOTS: u32 = 6;
const SUPPLY: u64 = 10_000;
const MAX_MONEY: u64 = 2_100_000_000_000_000;
const MAX_WITNESS_TXS: usize = 64;
const MAX_TX_BYTES: usize = 2_000_000;
pub const MAX_WITNESS_BYTES: usize = 8 * 1024 * 1024;

type Hash = [u8; 32];
type Point = [u8; 36];
type Sha256 = fn(&[u8]) -> Hash;
type Check<T> = Result<T, &'static str>;

struct Cursor<'a>(&'a [u8]);

impl<'a> Cursor<'a> {
    fn take(&mut self, n: usize) -> Check<&'a [u8]> {
        if n > self.0.len() {
            return Err("truncated wire field");
        }
        let (prefix, rest) = self.0.split_at(n);
        self.0 = rest;
        Ok(prefix)
    }

    fn array<const N: usize>(&mut self) -> Check<[u8; N]> {
        Ok(self.take(N)?.try_into().unwrap())
    }

    fn u32(&mut self) -> Check<u32> {
        Ok(u32::from_le_bytes(self.array()?))
    }

    fn compact(&mut self) -> Check<usize> {
        let [marker] = self.array()?;
        let value = match marker {
            0..=252 => return Ok(usize::from(marker)),
            253 => u64::from(u16::from_le_bytes(self.array()?)),
            254 => u64::from(self.u32()?),
            255 => u64::from_le_bytes(self.array()?),
        };
        let minimum = match marker {
            253 => 253,
            254 => 1 << 16,
            _ => 1 << 32,
        };
        if value < minimum {
            return Err("noncanonical CompactSize");
        }
        usize::try_from(value).map_err(|_| "wire length overflow")
    }

    fn cut(&mut self, cap: usize) -> Check<&'a [u8]> {
        let size = self.u32()? as usize;
        if size > cap {
            return Err("length exceeds the ColorRoot proof profile");
        }
        self.take(size)
    }
}

struct Input {
    point: Point,
    signed: bool,
    sequence: u32,
}

struct Output<'a> {
    value: u64,
    script: &'a [u8],
    script_field: &'a [u8],
    wire: &'a [u8],
}

#[derive(Clone, Copy)]
struct Coin {
    value: u64,
    owner: [u8; KEY_SIZE],
    frozen: bool,
}

impl Coin {
    fn read_status(status: u8) -> Check<bool> {
        match status {
            0 => Ok(false),
            1 => Ok(true),
            _ => Err("wrong managed ColorRoot status"),
        }
    }
}

struct Tx<'a> {
    version: u32,
    inputs: Vec<Input>,
    outputs: Vec<Output<'a>>,
    locktime: u32,
}

impl<'a> Tx<'a> {
    fn parse(raw: &'a [u8]) -> Check<Self> {
        let mut r = Cursor(raw);
        let version = r.u32()?;
        let count = r.compact()?;
        if count == 0 || count > r.0.len() / 41 {
            return Err("invalid transaction input count");
        }
        let mut inputs = Vec::with_capacity(count);
        for _ in 0..count {
            let point = r.array()?;
            let size = r.compact()?;
            let signed = !r.take(size)?.is_empty();
            let sequence = r.u32()?;
            inputs.push(Input { point, signed, sequence });
        }
        let count = r.compact()?;
        if count == 0 || count > r.0.len() / 9 {
            return Err("invalid transaction output count");
        }
        let mut outputs = Vec::with_capacity(count);
        for _ in 0..count {
            let start = r.0;
            let value = u64::from_le_bytes(r.array()?);
            if value > MAX_MONEY {
                return Err("invalid output satoshis");
            }
            let size = r.compact()?;
            let script = r.take(size)?;
            let wire = &start[..start.len() - r.0.len()];
            outputs.push(Output { value, script, script_field: &wire[8..], wire });
        }
        let locktime = r.u32()?;
        if !r.0.is_empty() {
            return Err("trailing transaction bytes");
        }
        Ok(Self { version, inputs, outputs, locktime })
    }
}

#[derive(Clone, Copy)]
struct Identity<'a>(&'a [u8]);

impl<'a> Identity<'a> {
    fn size_for_tag(tag: &[u8]) -> Check<usize> {
        match tag {
            MANAGED_TAG => Ok(MANAGED_IDENTITY_SIZE),
            LEGACY_TAG | BATCH_TAG => Ok(IDENTITY_SIZE),
            _ => Err("wrong ColorRoot covenant tag"),
        }
    }

    fn read(r: &mut Cursor<'a>) -> Check<Self> {
        let start = r.0;
        let end = Self::size_for_tag(r.take(3)?)?;
        r.take(end - 3)?;
        let identity = &start[..end];
        if end == MANAGED_IDENTITY_SIZE && !matches!(identity[IDENTITY_SIZE], 2 | 3) {
            return Err("wrong managed ColorRoot manager key encoding");
        }
        Ok(Self(identity))
    }

    fn managed(self) -> bool {
        self.0.starts_with(MANAGED_TAG)
    }

    fn batched(self) -> bool {
        !self.0.starts_with(LEGACY_TAG)
    }

    fn anchor(self) -> Point {
        self.0[3..39].try_into().unwrap()
    }

    fn state_len(self) -> usize {
        self.0.len() + KEY_SIZE + usize::from(self.managed())
    }

    fn check_managed_code_size(self, code: &[u8]) -> Check<()> {
        if self.managed() && !(253..32_768 - self.state_len() - 3).contains(&code.len()) {
            return Err("wrong compiled managed ColorRoot covenant size");
        }
        Ok(())
    }
}

struct Graph<'a> {
    identity: Identity<'a>,
    anchor: Point,
    script_code: &'a [u8],
    txs: BTreeMap<Hash, Tx<'a>>,
    hash: Sha256,
}

#[derive(Default)]
struct Traversal {
    active: BTreeSet<Hash>,
    validated: BTreeSet<Hash>,
    consumed: BTreeSet<Point>,
}

fn txid(point: &Point) -> Hash {
    point[..32].try_into().unwrap()
}

fn p2pkh(script: &[u8]) -> bool {
    script.len() == 25 && script[..3] == [0x76, 0xa9, 0x14] && script[23..] == [0x88, 0xac]
}

impl<'a> Graph<'a> {
    fn get(&self, point: &Point) -> Check<(&Tx<'a>, &Output<'a>)> {
        let tx = self.txs.get(&txid(point)).ok_or("missing ancestor transaction")?;
        let vout = u32::from_le_bytes(point[32..].try_into().unwrap()) as usize;
        let output = tx.outputs.get(vout).ok_or("ancestor output index out of range")?;
        Ok((tx, output))
    }

    fn coin(&self, output: &Output) -> Check<Coin> {
        let script = output.script;
        let state_len = self.identity.state_len();
        let holder_start = 2 + self.identity.0.len();
        let holder_end = holder_start + KEY_SIZE;
        let code_start = state_len + 3;
        if script.len() != code_start + self.script_code.len()
            || script[..2] != [0x4c, state_len as u8]
            || script[2..holder_start] != *self.identity.0
            || !matches!(script[holder_start], 2 | 3)
            || script[code_start - 1] != 0xab
            || script[code_start..] != *self.script_code
            || !(1..=SUPPLY).contains(&output.value)
        {
            return Err("output is not a canonical ColorRoot coin");
        }
        let frozen = self.identity.managed() && Coin::read_status(script[holder_end])?;
        Ok(Coin {
            value: output.value,
            owner: script[holder_start..holder_end].try_into().unwrap(),
            frozen,
        })
    }

    fn colored_outputs(&self, outputs: &[Output]) -> Check<Vec<Coin>> {
        let mut coins = Vec::new();
        for output in outputs {
            let Ok(coin) = self.coin(output) else { break };
            if coins.len() == 2 {
                return Err("extra colored output");
            }
            coins.push(coin);
        }
        Ok(coins)
    }

    fn ordinary(&self, point: &Point) -> Check<&Output<'a>> {
        let (_, output) = self.get(point)?;
        if output.value == 0 || !p2pkh(output.script) {
            return Err("ordinary funding must be a positive P2PKH output");
        }
        Ok(output)
    }

    fn check_change(&self, outputs: &[Output], sponsor: &Output) -> Check<()> {
        match outputs {
            [] => Ok(()),
            [change] if change.script == sponsor.script && change.value > 0 && change.value < sponsor.value => Ok(()),
            _ => Err("invalid ordinary sponsor change or fee"),
        }
    }

    fn issue(&self, tx: &Tx, walk: &mut Traversal) -> Check<()> {
        let [issuer, sponsor] = tx.inputs.as_slice() else {
            return Err("wrong authorized issuance input count");
        };
        if self.identity.managed() && !walk.consumed.insert(sponsor.point) {
            return Err("an ordinary sponsor outpoint was consumed twice");
        }
        let issuer = self.ordinary(&issuer.point)?;
        let sponsor = self.ordinary(&sponsor.point)?;
        let (coin, change) = tx.outputs.split_first().ok_or("missing issued output")?;
        if self.coin(coin)?.frozen {
            return Err("managed issuance must produce an active coin");
        }
        if coin.value != SUPPLY || issuer.value < SUPPLY {
            return Err("incorrect issued supply");
        }
        let change = if issuer.value == SUPPLY {
            change
        } else {
            let (refund, change) = change.split_first().ok_or("missing ordinary issuer change")?;
            if refund.script != issuer.script || refund.value != issuer.value - SUPPLY {
                return Err("invalid ordinary issuer change");
            }
            change
        };
        self.check_change(change, sponsor)
    }

    fn check_batch_companion(&self, point: &Point) -> Check<()> {
        if self.identity.batched()
            && (point[..32] != self.identity.0[71..103]
                || u32::from_le_bytes(point[32..].try_into().unwrap()) >= VERIFIER_SLOTS)
        {
            return Err("incorrect proof companion batch slot");
        }
        Ok(())
    }

    fn transfer(&self, tx: &Tx, walk: &mut Traversal) -> Check<()> {
        if !matches!(tx.inputs.len(), 3 | 4) {
            return Err("no authorized issuance anchor and invalid transfer input shape");
        }
        let token_count = tx.inputs.len() - 2;
        let sponsor_point = &tx.inputs[token_count].point;
        if self.identity.managed() {
            let (parent, _) = self.get(sponsor_point)?;
            let vout = u32::from_le_bytes(sponsor_point[32..].try_into().unwrap());
            if parent.version != 2 || !(1..=4).contains(&parent.inputs.len()) || vout >= 4 {
                return Err("invalid managed sponsor parent shape");
            }
            if !walk.consumed.insert(*sponsor_point) {
                return Err("an ordinary sponsor outpoint was consumed twice");
            }
        }
        let sponsor = self.ordinary(sponsor_point)?;
        let companion_point = &tx.inputs[token_count + 1].point;
        if self.identity.batched() {
            // The locally approved batch txid identifies the verifier outputs on the adopted chain.
            self.check_batch_companion(companion_point)?;
            if !walk.consumed.insert(*companion_point) {
                return Err("a verifier batch slot was consumed twice");
            }
        } else {
            let (_, companion) = self.get(companion_point)?;
            if companion.value != 0 || (self.hash)(companion.script_field) != self.identity.0[71..] {
                return Err("incorrect proof companion prevout");
            }
        }
        let mut inputs = Vec::with_capacity(token_count);
        for input in &tx.inputs[..token_count] {
            if !walk.consumed.insert(input.point) {
                return Err("a colored outpoint was consumed twice");
            }
            inputs.push(self.coin(self.visit(&input.point, walk)?)?);
        }
        let outputs = self.colored_outputs(&tx.outputs)?;
        validate_transition(&inputs, &outputs)?;
        self.check_change(&tx.outputs[outputs.len()..], sponsor)
    }

    fn visit(&self, point: &Point, walk: &mut Traversal) -> Check<&Output<'a>> {
        let (tx, output) = self.get(point)?;
        self.coin(output)?;
        let id = txid(point);
        if walk.validated.contains(&id) {
            return Ok(output);
        }
        if !walk.active.insert(id) {
            return Err("cyclic ancestry");
        }
        let mut inputs = BTreeSet::new();
        if tx.version != 2 || tx.locktime != 0 || tx.inputs.iter().any(|i| {
            !i.signed || i.sequence != u32::MAX || !inputs.insert(i.point)
        }) {
            return Err("invalid ColorRoot transaction version, witness or duplicate input");
        }
        if tx.inputs[0].point == self.anchor {
            if !walk.consumed.insert(self.anchor) {
                return Err("issuance anchor was consumed twice");
            }
            self.issue(tx, walk)?;
        } else {
            if inputs.contains(&self.anchor) {
                return Err("issuance anchor is outside the designated input");
            }
            self.transfer(tx, walk)?;
        }
        walk.active.remove(&id);
        walk.validated.insert(id);
        Ok(output)
    }
}

fn validate_transition(inputs: &[Coin], outputs: &[Coin]) -> Check<()> {
    if !matches!((inputs.len(), outputs.len()), (1, 1 | 2) | (2, 1))
        || inputs.iter().map(|coin| coin.value).sum::<u64>()
            != outputs.iter().map(|coin| coin.value).sum::<u64>()
    {
        return Err("incorrect colored shape or satoshi conservation");
    }
    // The adopted chain validates the actual signatures and witness action.
    // A management transition is determined here by the authenticated coins.
    if let ([input], [output]) = (inputs, outputs) {
        if input.frozen != output.frozen && input.owner == output.owner {
            return Ok(());
        }
    }
    if inputs.iter().chain(outputs).any(|coin| coin.frozen) {
        return Err("managed freeze or unfreeze must only change one coin's status");
    }
    Ok(())
}

fn sha256d(hash: Sha256, bytes: &[u8]) -> Hash {
    hash(&hash(bytes))
}

/// Prove the graph relation. The confirmed profile relies on adopted BSV
/// consensus for signatures and spend uniqueness of the real ledger.
pub fn prove_reachable(body: &[u8], hash: Sha256) -> Check<Hash> {
    if body.len() > MAX_WITNESS_BYTES {
        return Err("ancestry witness exceeds the ColorRoot proof profile");
    }
    let mut r = Cursor(body);
    if r.take(WITNESS_DOMAIN.len())? != WITNESS_DOMAIN {
        return Err("wrong lineage witness domain");
    }
    let identity = Identity::read(&mut r)?;
    let anchor = identity.anchor();
    let point = r.array()?;
    let script_code = r.cut(32_768)?;
    if script_code.is_empty() {
        return Err("empty compiled ColorRoot covenant");
    }
    identity.check_managed_code_size(script_code)?;
    let count = r.u32()? as usize;
    if !(1..=MAX_WITNESS_TXS).contains(&count) {
        return Err("transaction count exceeds the ColorRoot proof profile");
    }
    let mut txs = BTreeMap::new();
    for _ in 0..count {
        let raw = r.cut(MAX_TX_BYTES)?;
        if txs.insert(sha256d(hash, raw), Tx::parse(raw)?).is_some() {
            return Err("duplicate transaction in the ancestry witness");
        }
    }
    if !r.0.is_empty() {
        return Err("trailing lineage witness bytes");
    }
    let graph = Graph { identity, anchor, script_code, txs, hash };
    let output = graph.visit(&point, &mut Traversal::default())?;
    graph.claim(&point, output)
}

pub fn prove_frame(frame: &[u8], hash: Sha256) -> Check<Hash> {
    let mut r = Cursor(frame);
    let body = r.cut(MAX_WITNESS_BYTES)?;
    if !r.0.is_empty() {
        return Err("trailing lineage frame bytes");
    }
    prove_reachable(body, hash)
}

impl Graph<'_> {
    fn claim(&self, point: &Point, output: &Output) -> Check<Hash> {
        let coin = self.coin(output)?;
        let code_digest = (self.hash)(self.script_code);
        Ok(self.coin_claim(point, coin, output.wire, &code_digest))
    }

    fn coin_claim(&self, point: &Point, coin: Coin, wire: &[u8], code_digest: &Hash) -> Hash {
        let mut claim = Vec::with_capacity(CLAIM_DOMAIN.len() + self.identity.0.len() + 32 + 36 + 8 + KEY_SIZE + 32);
        claim.extend_from_slice(CLAIM_DOMAIN);
        claim.extend_from_slice(self.identity.0);
        claim.extend_from_slice(code_digest);
        claim.extend_from_slice(point);
        claim.extend_from_slice(&coin.value.to_le_bytes());
        claim.extend_from_slice(&coin.owner);
        claim.extend_from_slice(&sha256d(self.hash, wire));
        sha256d(self.hash, &claim)
    }
}

mod renewal;
pub use renewal::{prove_renewal, prove_renewal_from_reader};

#[cfg(all(test, feature = "native"))]
mod tests;
