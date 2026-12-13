//! Byte-exact BTP thin-envelope carriage under the bounded unbound profile.

use crate::bsv_wire::{compact_into, Reader};
use crate::types::{Result, MAX_MONEY};

pub const PROFILE: &str = "yns.btp-unbound/1";
pub const MAX_CARRIER_BYTES: usize = 4096;

const MAX_INPUTS: u64 = 16;
const MAX_OUTPUTS: u64 = 16;
const TAG: &[u8] = &[0x15, 0xd6, 0x3e, 0xdd];
const TAG_PUSH: &[u8] = &[4, 0x15, 0xd6, 0x3e, 0xdd];
const OP_2DROP: u8 = 0x6d;
const SMALL_INTEGERS: [u8; 16] = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16];

impl<'a> Reader<'a> {
    // Script Push bodies are opaque and never recursively interpreted.
    fn script_token(&mut self) -> Result<Option<&'a [u8]>> {
        let length = match self.byte()? {
            short @ 0..=75 => u64::from(short),
            76 => self.little_endian(1)?,
            77 => self.little_endian(2)?,
            78 => self.little_endian(4)?,
            79 => return Ok(Some(b"\x81")),
            number @ 81..=96 => {
                let index = usize::from(number - 81);
                return Ok(Some(&SMALL_INTEGERS[index..=index]));
            }
            _ => return Ok(None),
        };
        let length = usize::try_from(length).map_err(|_| "BTP Script Push exceeds bounds")?;
        Ok(Some(self.take(length)?))
    }
}

fn reject_tags(script: &[u8]) -> Result<()> {
    let mut reader = Reader::new(script);
    while !reader.remaining().is_empty() {
        if reader.script_token()? == Some(TAG) {
            return Err("unexpected top-level BTP tag in input script".into());
        }
    }
    Ok(())
}

struct Framing<'a> {
    prefix: &'a [u8],
    first_script: &'a [u8],
    suffix: &'a [u8],
}

impl<'a> Framing<'a> {
    fn parse(raw: &'a [u8]) -> Result<Self> {
        if raw.len() > MAX_CARRIER_BYTES {
            return Err("BTP carrier exceeds 4,096 bytes".into());
        }
        let mut reader = Reader::new(raw);
        reader.take(4)?;
        let inputs = reader.compact()?;
        if !(1..=MAX_INPUTS).contains(&inputs) {
            return Err("BTP carrier input count is outside bounds".into());
        }
        reader.take(36)?;
        let prefix = &raw[..reader.position()];
        let first_script = reader.sized_bytes()?;
        let suffix = reader.remaining();
        reader.take(4)?;
        for _ in 1..inputs {
            reader.take(36)?;
            reject_tags(reader.sized_bytes()?)?;
            reader.take(4)?;
        }
        let outputs = reader.compact()?;
        if !(1..=MAX_OUTPUTS).contains(&outputs) {
            return Err("BTP carrier output count is outside bounds".into());
        }
        for _ in 0..outputs {
            if reader.little_endian(8)? > MAX_MONEY {
                return Err("invalid BTP carrier output amount".into());
            }
            reader.sized_bytes()?;
        }
        reader.take(4)?;
        if !reader.remaining().is_empty() {
            return Err("trailing transaction bytes in BTP carrier".into());
        }
        Ok(Self {
            prefix,
            first_script,
            suffix,
        })
    }

    fn assemble(&self, envelope: &[u8], script: &[u8]) -> Result<Vec<u8>> {
        let script_length = envelope.len() + script.len();
        let mut raw = Vec::new();
        raw.extend_from_slice(self.prefix);
        compact_into(&mut raw, script_length as u64);
        raw.extend_from_slice(envelope);
        raw.extend_from_slice(script);
        raw.extend_from_slice(self.suffix);
        if raw.len() > MAX_CARRIER_BYTES {
            return Err("BTP carrier exceeds 4,096 bytes".into());
        }
        Ok(raw)
    }
}

fn append_canonical_push(bytes: &[u8], out: &mut Vec<u8>) -> Result<()> {
    match bytes {
        [] => out.push(0),
        [0x81] => out.push(79),
        [number @ 1..=16] => out.push(80 + number),
        _ => {
            match bytes.len() {
                1..=75 => out.push(bytes.len() as u8),
                76..=255 => out.extend_from_slice(&[76, bytes.len() as u8]),
                length => {
                    let length =
                        u16::try_from(length).map_err(|_| "BTP Script Push exceeds bounds")?;
                    out.push(77);
                    out.extend_from_slice(&length.to_le_bytes());
                }
            }
            out.extend_from_slice(bytes);
        }
    }
    Ok(())
}

/// Attach one unbound envelope at byte zero of the first input script.
pub fn wrap(txclean: &[u8], payload: &[u8]) -> Result<Vec<u8>> {
    if payload.len() > MAX_CARRIER_BYTES {
        return Err("BTP payload exceeds bounds".into());
    }
    let framing = Framing::parse(txclean)?;
    reject_tags(framing.first_script)?;
    let mut subject = vec![0]; // canonical CompactSize binding count
    subject.extend_from_slice(payload);
    let mut envelope = TAG_PUSH.to_vec();
    append_canonical_push(&subject, &mut envelope)?;
    envelope.push(OP_2DROP);
    framing.assemble(&envelope, framing.first_script)
}

/// Remove the one approved envelope, returning exact TXclean bytes and opaque data.
pub fn unwrap(txfull: &[u8]) -> Result<(Vec<u8>, Vec<u8>)> {
    let framing = Framing::parse(txfull)?;
    let envelope = framing
        .first_script
        .strip_prefix(TAG_PUSH)
        .ok_or("expected the canonical BTP tag at input zero byte zero")?;
    let mut reader = Reader::new(envelope);
    let subject = reader.script_token()?.ok_or("expected BTP subject Push")?;
    let mut canonical_push = Vec::new();
    append_canonical_push(subject, &mut canonical_push)?;
    if canonical_push != envelope[..reader.position()] {
        return Err("noncanonical BTP subject Push".into());
    }
    if reader.byte()? != OP_2DROP {
        return Err("BTP envelope requires OP_2DROP".into());
    }
    let mut data = Reader::new(subject);
    if data.compact()? != 0 {
        return Err("BTP unbound carriage requires zero output bindings".into());
    }
    let clean_script = reader.remaining();
    reject_tags(clean_script)?;
    Ok((
        framing.assemble(&[], clean_script)?,
        data.remaining().to_vec(),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn transaction(inputs: &[&[u8]], outputs: &[(u64, &[u8])]) -> Vec<u8> {
        let mut tx = vec![0x33, 0x71, 0x00, 0x80, inputs.len() as u8];
        for (index, script) in inputs.iter().enumerate() {
            tx.extend_from_slice(&[index as u8; 36]);
            tx.push(script.len() as u8);
            tx.extend_from_slice(script);
            tx.extend_from_slice(&[0xfc, 0xff, 0xff, 0xff]);
        }
        tx.push(outputs.len() as u8);
        for (amount, script) in outputs {
            tx.extend_from_slice(&amount.to_le_bytes());
            tx.push(script.len() as u8);
            tx.extend_from_slice(script);
        }
        tx.extend_from_slice(&[0x81, 0x42, 0x15, 0x72]);
        tx
    }

    #[test]
    fn preserves_all_transaction_bytes_at_push_and_length_boundaries() {
        let clean = transaction(
            &[b"\x51", b"\x4c\x01\x51"],
            &[(0, b""), (MAX_MONEY, b"\x4e")],
        );
        for size in [0, 1, 74, 75, 76, 244, 245, 254, 255, 256, 2000] {
            let opaque = vec![0x6d; size];
            let wrapped = wrap(&clean, &opaque).unwrap();
            assert_eq!(unwrap(&wrapped), Ok((clean.clone(), opaque)));
        }
        let clean = transaction(&[b""], &[(0, b"")]);
        let maximum_payload = vec![0; MAX_CARRIER_BYTES - clean.len() - 12];
        let wrapped = wrap(&clean, &maximum_payload).unwrap();
        assert_eq!(wrapped.len(), MAX_CARRIER_BYTES);
        assert_eq!(
            unwrap(&wrapped),
            Ok((clean.clone(), maximum_payload.clone()))
        );
        let mut oversized = maximum_payload;
        oversized.push(0);
        assert!(wrap(&clean, &oversized).is_err());
    }

    #[test]
    fn treats_push_bodies_as_opaque_but_rejects_extra_top_level_tags() {
        let opaque = [&[TAG_PUSH.len() as u8][..], TAG_PUSH].concat();
        let clean = transaction(&[&opaque, &opaque], &[(42, TAG_PUSH)]);
        let carried = wrap(&clean, TAG_PUSH).unwrap();
        assert_eq!(unwrap(&carried), Ok((clean, TAG_PUSH.to_vec())));
        for scripts in [[TAG_PUSH, b""], [b"", TAG_PUSH]] {
            assert!(wrap(&transaction(&scripts, &[(0, b"")]), b"data").is_err());
        }
        let noncanonical_tag = [&[0x4c, 4][..], TAG].concat();
        assert!(wrap(&transaction(&[&noncanonical_tag], &[(0, b"")]), b"data").is_err());
        let full_script = [&TAG_PUSH[..], &[1, 0, OP_2DROP], TAG_PUSH].concat();
        assert!(unwrap(&transaction(&[&full_script], &[(0, b"")])).is_err());
    }

    #[test]
    fn enforces_the_one_unbound_canonical_envelope_at_input_zero() {
        let valid = [TAG_PUSH, &[1, 0, OP_2DROP]].concat();
        let moved = [&[0x51][..], valid.as_slice()].concat();
        let noncanonical_subject = [TAG_PUSH, &[0x4c, 1, 0, OP_2DROP]].concat();
        let wrong_drop = [TAG_PUSH, &[1, 0, 0x75]].concat();
        let bound = [TAG_PUSH, &[5, 1, 0, 0, 0, 0, OP_2DROP]].concat();
        let nonminimal_binding_count = [TAG_PUSH, &[3, 0xfd, 0, 0, OP_2DROP]].concat();
        for script in [
            &moved,
            &noncanonical_subject,
            &wrong_drop,
            &bound,
            &nonminimal_binding_count,
        ] {
            assert!(unwrap(&transaction(&[script], &[(0, b"")])).is_err());
        }
        assert!(unwrap(&transaction(&[b"", &valid], &[(0, b"")])).is_err());
    }

    #[test]
    fn rejects_incomplete_or_noncanonical_transaction_frames() {
        let clean = transaction(&[b""], &[(0, b"")]);
        let full = wrap(&clean, b"proof").unwrap();
        for stop in 0..full.len() {
            assert!(unwrap(&full[..stop]).is_err());
        }
        let mut trailing = full.clone();
        trailing.push(0);
        assert!(unwrap(&trailing).is_err());
        let nonminimal = [&full[..4], &[253, 1, 0], &full[5..]].concat();
        assert!(unwrap(&nonminimal).is_err());
        let oversize_script = [&clean[..41], &[255, 0, 0, 0, 0, 1, 0, 0, 0], &clean[42..]].concat();
        assert!(wrap(&oversize_script, b"proof").is_err());
        assert!(wrap(&transaction(&[b"\x4d\x00"], &[(0, b"")]), b"").is_err());
        assert!(wrap(&transaction(&[&b""[..]; 17], &[(0, b"")]), b"").is_err());
        assert!(wrap(&transaction(&[b""], &[(0, &b""[..]); 17]), b"").is_err());
        assert!(wrap(&transaction(&[b""], &[]), b"").is_err());
        assert!(wrap(&transaction(&[b""], &[(MAX_MONEY + 1, b"")]), b"").is_err());
    }
}
