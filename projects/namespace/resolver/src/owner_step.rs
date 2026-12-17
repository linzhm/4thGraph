//! Fixed v11 archival checks only. No chain or deployment authority.
//! Owner HASH160 and transaction policy are checked by the companion Script replay.
use crate::bsv_wire::{compact_into, hash256, Reader};
use crate::smt::hash;
use crate::types::{verify_authorization, Id, Result};
use k256::ecdsa::Signature;

const PRIOR: &[u8; 191] = include_bytes!("../../reference/fixtures/claim-v11/settle.bin");
const NEXT: &[u8; 191] = include_bytes!("../../reference/fixtures/claim-v11/endpoint.bin");

#[cfg(test)]
fn rows(name: &str) -> Vec<Vec<u8>> {
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../reference/fixtures/claim-v11")
        .join(name);
    let out = std::process::Command::new("gzip")
        .arg("-dc")
        .arg(path)
        .output()
        .unwrap();
    assert!(out.status.success());
    std::str::from_utf8(&out.stdout)
        .unwrap()
        .lines()
        .map(|line| hex::decode(line).unwrap())
        .collect()
}

#[cfg(test)]
fn archive(name: &str) -> Vec<u8> {
    rows(name).pop().unwrap()
}

// Return the actual digest and witness operands, never a proof-valid flag.
struct Authorization<'a> {
    key: &'a [u8],
    signature: Signature,
    digest: [u8; 32],
    image: &'a [u8],
}
impl Authorization<'_> {
    fn verify(&self) -> Result<()> {
        verify_authorization(
            &hex::encode(self.key),
            &hex::encode(self.signature.to_bytes()),
            Id(self.digest),
        )
    }
}

fn operands<'a>(prior: &[u8; 191], old: &[u8], raw: &'a [u8]) -> Result<Authorization<'a>> {
    if hash(old) != prior[151..183] || old.len() != 15232 || old[11 + 131] != 0xab {
        return Err("prior Lease".into());
    }
    let mut t = Reader::new(raw);
    let mut image = t.take(4)?.to_vec();
    if t.compact()? != 2 {
        return Err("expected Lease and sponsor".into());
    }
    let lease = t.take(36)?;
    if lease != &prior[115..151] {
        return Err("disconnected input zero".into());
    }
    let witness = t.sized_bytes()?;
    let sequence = t.take(4)?;
    let sponsor = t.take(36)?;
    t.sized_bytes()?;
    let sponsor_sequence = t.take(4)?;
    if t.compact()? != 6 {
        return Err("expected Lease and five fee outputs".into());
    }
    let start = t.position();
    for _ in 0..6 {
        t.take(8)?;
        t.sized_bytes()?;
    }
    let outputs = &raw[start..t.position()];
    let locktime = t.take(4)?;
    if !t.remaining().is_empty() {
        return Err("trailing transaction bytes".into());
    }
    image.extend(hash256(&[lease, sponsor].concat()));
    image.extend(hash256(&[sequence, sponsor_sequence].concat()));
    image.extend(lease);
    // Fixed v11 TxOut header (11), then the Lease data push and OP_CODESEPARATOR.
    let code = &old[11 + 132..];
    compact_into(&mut image, code.len() as u64);
    image.extend(code);
    image.extend(&old[..8]);
    image.extend(sequence);
    image.extend(hash256(outputs));
    image.extend(locktime);
    image.extend(0x41u32.to_le_bytes());
    let mut w = Reader::new(witness);
    if w.byte()? != 36 || w.take(36)? != sponsor || w.byte()? != 0x4c {
        return Err("sponsor push".into());
    }
    let len = w.byte()? as usize;
    let intent = w.take(len)?;
    if intent.len() < 99 || intent[0] != 1 || intent.last() != Some(&0x41) || w.byte()? != 0x4d {
        return Err("transfer intent".into());
    }
    let n = w.little_endian(2)? as usize;
    let encoded = w.take(n)?;
    if !w.remaining().is_empty() || encoded != image {
        return Err("different preimage".into());
    }
    let signature = Signature::from_der(&intent[90..len - 1]).map_err(|_| "DER")?;
    Ok(Authorization {
        key: &intent[57..90],
        signature,
        digest: hash256(&image),
        image: encoded,
    })
}

#[test]
fn archived_transfer() {
    let settled = archive("base.hex.gz");
    let moved = archive("transfer.hex.gz");
    assert_eq!(hash256(&settled), PRIOR[115..147]);
    assert_eq!(&PRIOR[..115], &NEXT[..115]);
    assert_eq!(hash256(&moved), NEXT[115..147]);
    let old = &settled[131381..settled.len() - 4];
    let auth = operands(PRIOR, old, &moved).unwrap();
    auth.verify().unwrap();
    println!(
        "k256 owner digest {} ({} bytes)",
        hex::encode(auth.digest),
        auth.image.len()
    );
    let mut altered = moved.clone();
    altered[37] ^= 1;
    assert!(matches!(operands(PRIOR,old,&altered),Err(e) if e=="disconnected input zero"));
    let mut other = auth.key.to_vec();
    other[0] ^= 1;
    assert!(Authorization {
        key: &other,
        ..auth
    }
    .verify()
    .is_err());
    // Refresh the buyer, intent, hashOutputs and txid without changing the signature.
    let output = moved.len() - 4 - 15232 - 5 * 34;
    assert_eq!(hash(&moved[output..output + 15232]), NEXT[151..183]);
    let mut buyer = moved.clone();
    buyer[output + 11 + 35] ^= 1;
    let witness = 44;
    buyer[witness + 40] ^= 1;
    let commitment = hash256(&buyer[output..buyer.len() - 4]);
    let at = witness + 203 + auth.image.len() - 40;
    buyer[at..at + 32].copy_from_slice(&commitment);
    assert_ne!(hash256(&buyer), NEXT[115..147]);
    let changed = operands(PRIOR, old, &buyer).unwrap();
    assert_ne!(changed.digest, auth.digest);
    assert!(changed.verify().is_err());
}

/// Non-deserializable fragment. The predecessor signer is NOT the recipient.
/// This profile has no network, currentness or delegated child statement.
#[derive(Debug)]
pub struct CheckedTransfer {
    endpoint: crate::types::Outpoint,
    recipient: [u8; 20],
}
impl CheckedTransfer {
    pub fn terminal(&self) -> &'static str {
        "money."
    }
    pub fn endpoint(&self) -> crate::types::Outpoint {
        self.endpoint
    }
    pub fn recipient_hash160(&self) -> [u8; 20] {
        self.recipient
    }
    pub fn statement(&self) -> &'static [u8; 191] {
        NEXT
    }
}

fn first_output(raw: &[u8]) -> Result<&[u8]> {
    let mut r = Reader::new(raw);
    r.take(4)?;
    for _ in 0..r.compact()? {
        r.take(36)?;
        r.sized_bytes()?;
        r.take(4)?;
    }
    if r.compact()? == 0 {
        return Err("missing Lease".into());
    }
    let start = r.position();
    r.take(8)?;
    r.sized_bytes()?;
    Ok(&raw[start..r.position()])
}

/// Only the exact archived bytes are eligible. Check backward txid links
/// to the pinned root and the signed final transition. This is not BASE
/// execution, a general issuance verifier or a source of selected heads.
pub fn check_v11(terminal: &str, base: &[Vec<u8>], moved: &[u8]) -> Result<CheckedTransfer> {
    use crate::types::Outpoint;
    if terminal != "money."
        || terminal.as_bytes() != &NEXT[77..83]
        || &NEXT[..8] != b"YNSLIN01"
        || PRIOR[..115] != NEXT[..115]
    {
        return Err("wrong v11 terminal".into());
    }
    if base.len() != 8 {
        return Err("incomplete issuance history".into());
    }
    let mut previous = [0u8; 32];
    for (i, row) in base.iter().enumerate() {
        let outputs = crate::bsv_wire::output_values(row)?;
        if i > 0 {
            let mut r = Reader::new(row);
            r.take(4)?;
            if r.compact()? == 0
                || r.take(32)? != previous
                || r.little_endian(4)? != [0, 0, 1, 1, 1, 1, 0, 0][i]
            {
                return Err("disconnected issuance history".into());
            }
        }
        previous = hash256(row);
        if i == 0 && previous != PRIOR[8..40] {
            return Err("wrong fixed root".into());
        }
        if (1..=4).contains(&i) && outputs.len() < 2 {
            return Err("absent expansion".into());
        }
    }
    if previous != PRIOR[115..147] || hash256(moved) != NEXT[115..147] || NEXT[147..151] != [0; 4] {
        return Err("different archived endpoint".into());
    }
    let old = first_output(&base[7])?;
    let auth = operands(PRIOR, old, moved)?;
    auth.verify()?;
    if auth.image.len() != 15248 {
        return Err("unexpected image".into());
    }
    let output = first_output(moved)?;
    if output.len() != 15232 || hash(output) != NEXT[151..183] {
        return Err("different successor".into());
    }
    let mut txid = hash256(moved);
    txid.reverse();
    Ok(CheckedTransfer {
        endpoint: Outpoint {
            txid: Id(txid),
            vout: 0,
        },
        recipient: output[46..66].try_into().unwrap(),
    })
}

#[test]
fn fixed_history_only() {
    let mut base = rows("base.hex.gz");
    let moved = archive("transfer.hex.gz");
    let checked = check_v11("money.", &base, &moved).unwrap();
    assert_eq!(
        hex::encode(checked.recipient_hash160()),
        "06afd46bcdfd22ef94ac122aa11f241244a37ecc"
    );
    assert_eq!(
        String::from(checked.endpoint().txid),
        "8263fc427471acbcd90340b9107ea3322fd970696a87ba717a43c4188802aa34"
    );
    assert!(check_v11("pay.mo", &base, &moved).is_err());
    base.remove(3);
    assert!(check_v11("money.", &base, &moved).is_err());
    base.insert(3, base[2].clone());
    assert!(check_v11("money.", &base, &moved).is_err());
}
