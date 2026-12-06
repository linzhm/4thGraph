//! ColorRoot's bounded transaction-graph relation shared by the zkVM and native replay.

use std::collections::{BTreeMap, BTreeSet};

const WITNESS_DOMAIN: &[u8] = b"ColorRoot/lineage-witness/v1\0";
const CLAIM_DOMAIN: &[u8] = b"ColorRoot/confirmed-lineage/v1\0";
const LEGACY_TAG: &[u8] = b"CR\x02";
const BATCH_TAG: &[u8] = b"CR\x03";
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

struct Graph<'a> {
    identity: [u8; 103],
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

fn check_identity_tag(identity: &[u8; 103]) -> Check<()> {
    if identity.starts_with(LEGACY_TAG) || identity.starts_with(BATCH_TAG) {
        Ok(())
    } else {
        Err("wrong ColorRoot covenant tag")
    }
}

impl<'a> Graph<'a> {
    fn get(&self, point: &Point) -> Check<(&Tx<'a>, &Output<'a>)> {
        let tx = self.txs.get(&txid(point)).ok_or("missing ancestor transaction")?;
        let vout = u32::from_le_bytes(point[32..].try_into().unwrap()) as usize;
        let output = tx.outputs.get(vout).ok_or("ancestor output index out of range")?;
        Ok((tx, output))
    }

    fn holder(&self, output: &Output) -> Check<[u8; 33]> {
        let script = output.script;
        if script.len() != 139 + self.script_code.len()
            || script[..2] != [0x4c, 136]
            || script[2..105] != self.identity
            || !matches!(script[105], 2 | 3)
            || script[138] != 0xab
            || script[139..] != *self.script_code
            || !(1..=SUPPLY).contains(&output.value)
        {
            return Err("output is not a canonical ColorRoot coin");
        }
        Ok(script[105..138].try_into().unwrap())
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

    fn issue(&self, tx: &Tx) -> Check<()> {
        let [issuer, sponsor] = tx.inputs.as_slice() else {
            return Err("wrong authorized issuance input count");
        };
        let issuer = self.ordinary(&issuer.point)?;
        let sponsor = self.ordinary(&sponsor.point)?;
        let (coin, change) = tx.outputs.split_first().ok_or("missing issued output")?;
        self.holder(coin)?;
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
        if self.identity.starts_with(BATCH_TAG)
            && (point[..32] != self.identity[71..]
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
        let sponsor = self.ordinary(&tx.inputs[token_count].point)?;
        let companion_point = &tx.inputs[token_count + 1].point;
        if self.identity.starts_with(BATCH_TAG) {
            // The locally approved batch txid identifies the verifier outputs on the adopted chain.
            self.check_batch_companion(companion_point)?;
            if !walk.consumed.insert(*companion_point) {
                return Err("a verifier batch slot was consumed twice");
            }
        } else {
            let (_, companion) = self.get(companion_point)?;
            if companion.value != 0 || (self.hash)(companion.script_field) != self.identity[71..] {
                return Err("incorrect proof companion prevout");
            }
        }
        let mut colored_in = 0;
        for input in &tx.inputs[..token_count] {
            if !walk.consumed.insert(input.point) {
                return Err("a colored outpoint was consumed twice");
            }
            colored_in += self.visit(&input.point, walk)?.value;
        }
        let mut count = 0;
        let mut colored_out = 0;
        for output in &tx.outputs {
            if self.holder(output).is_err() {
                break;
            }
            colored_out += output.value;
            count += 1;
            if count > 2 {
                return Err("extra colored output");
            }
        }
        if !matches!((token_count, count), (1, 1 | 2) | (2, 1)) || colored_out != colored_in {
            return Err("incorrect colored shape or satoshi conservation");
        }
        self.check_change(&tx.outputs[count..], sponsor)
    }

    fn visit(&self, point: &Point, walk: &mut Traversal) -> Check<&Output<'a>> {
        let (tx, output) = self.get(point)?;
        self.holder(output)?;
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
            self.issue(tx)?;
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
    let identity: [u8; 103] = r.array()?;
    check_identity_tag(&identity)?;
    let anchor = identity[3..39].try_into().unwrap();
    let point = r.array()?;
    let script_code = r.cut(32_768)?;
    if script_code.is_empty() {
        return Err("empty compiled ColorRoot covenant");
    }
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
        let mut claim = CLAIM_DOMAIN.to_vec();
        claim.extend_from_slice(&self.identity);
        claim.extend_from_slice(&(self.hash)(self.script_code));
        claim.extend_from_slice(point);
        claim.extend_from_slice(&output.value.to_le_bytes());
        claim.extend_from_slice(&self.holder(output)?);
        claim.extend_from_slice(&sha256d(self.hash, output.wire));
        Ok(sha256d(self.hash, &claim))
    }
}

mod renewal;
pub use renewal::prove_renewal;
