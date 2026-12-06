use super::*;
use sha2::{Digest, Sha256 as Hasher};

fn coin(value: u64, holder: u8, frozen: bool) -> Coin {
    let mut owner = [holder; KEY_SIZE];
    owner[0] = 2;
    Coin {
        value,
        owner,
        frozen,
    }
}

#[test]
fn managed_transition_preserves_authorized_shape_holder_and_value() {
    let active = coin(SUPPLY, 7, false);
    let frozen = Coin {
        frozen: true,
        ..active
    };
    let transfer = coin(SUPPLY, 8, false);
    assert!(validate_transition(&[active], &[frozen]).is_ok());
    assert!(validate_transition(&[frozen], &[active]).is_ok());
    assert!(validate_transition(&[active], &[transfer]).is_ok());
    assert!(validate_transition(&[frozen], &[frozen]).is_err());
    assert!(validate_transition(&[frozen], &[transfer]).is_err());
    assert!(validate_transition(
        &[active],
        &[Coin {
            value: 9_999,
            ..frozen
        }]
    )
    .is_err());
    let left = coin(4_000, 7, false);
    let right = coin(6_000, 8, false);
    let frozen_left = Coin {
        frozen: true,
        ..left
    };
    assert!(validate_transition(&[active], &[left, right]).is_ok());
    assert!(validate_transition(&[left, right], &[active]).is_ok());
    assert!(validate_transition(&[active], &[frozen_left, right]).is_err());
    assert!(validate_transition(&[frozen_left, right], &[active]).is_err());
    assert!(validate_transition(&[right, frozen_left], &[active]).is_err());
}

fn hash(bytes: &[u8]) -> Hash {
    Hasher::digest(bytes).into()
}

fn point(txid: Hash, vout: u32) -> Point {
    let mut result = [0; 36];
    result[..32].copy_from_slice(&txid);
    result[32..].copy_from_slice(&vout.to_le_bytes());
    result
}

fn managed_txout(identity: &[u8], code: &[u8], coin: &Coin) -> Vec<u8> {
    let mut record = coin.value.to_le_bytes().to_vec();
    record.push(253);
    record.extend_from_slice(&u16::try_from(173 + code.len()).unwrap().to_le_bytes());
    record.extend_from_slice(&[0x4c, 170]);
    record.extend_from_slice(identity);
    record.extend_from_slice(&coin.owner);
    record.extend_from_slice(&[u8::from(coin.frozen), 0xab]);
    record.extend_from_slice(code);
    record
}

#[test]
fn renewal_authenticates_the_exact_parent_status_and_batch_point() {
    let batch = [7; 32];
    let mut identity = vec![2; MANAGED_IDENTITY_SIZE];
    identity[..3].copy_from_slice(MANAGED_TAG);
    identity[71..103].copy_from_slice(&batch);
    let code = [0x51; 253];
    let active = coin(SUPPLY, 4, false);
    let frozen = Coin {
        frozen: true,
        ..active
    };
    let active_wire = managed_txout(&identity, &code, &active);
    let frozen_wire = managed_txout(&identity, &code, &frozen);
    let parent = point([3; 32], 0);
    let graph = Graph {
        identity: Identity(&identity),
        anchor: Identity(&identity).anchor(),
        script_code: &code,
        txs: BTreeMap::new(),
        hash,
    };
    let parent_claim = graph
        .claim(
            &parent,
            &Output {
                value: active.value,
                script: &active_wire[11..],
                script_field: &active_wire[8..],
                wire: &active_wire,
            },
        )
        .unwrap();
    let renewal_id = [8; 32];
    let base_id = [9; 32];

    let witness = |status: u8, verifier_vout: u32| {
        let mut raw = vec![2, 0, 0, 0, 3];
        for input in [parent, point([4; 32], 0), point(batch, verifier_vout)] {
            raw.extend_from_slice(&input);
            raw.extend_from_slice(&[1, 0x51, 0xff, 0xff, 0xff, 0xff]);
        }
        raw.push(1);
        raw.extend_from_slice(&frozen_wire);
        raw.extend_from_slice(&[0; 4]);
        let mut frame = b"ColorRoot/renewal-witness/v1\0".to_vec();
        frame.extend_from_slice(&renewal_id);
        frame.extend_from_slice(&base_id);
        frame.extend_from_slice(&identity);
        frame.extend_from_slice(&point(sha256d(hash, &raw), 0));
        frame.extend_from_slice(&(code.len() as u32).to_le_bytes());
        frame.extend_from_slice(&code);
        frame.extend_from_slice(&(raw.len() as u32).to_le_bytes());
        frame.extend_from_slice(&raw);
        frame.push(0); // Approved base image.
        frame.extend_from_slice(&active.value.to_le_bytes());
        frame.extend_from_slice(&active.owner);
        frame.push(status);
        frame
    };
    let verify_parent = |image: &Hash, claim: &Hash| {
        if (*image, *claim) != (base_id, parent_claim) {
            return Err("wrong assumption");
        }
        Ok(())
    };
    let body = witness(0, 5);
    let stream = |body: &[u8]| {
        let mut remaining = body;
        prove_renewal_from_reader(
            body.len(),
            |out| {
                if out.len() >= 252 {
                    assert_eq!(out.as_ptr().align_offset(4), 0);
                    assert_eq!(out.len() % 4, 0);
                }
                let (next, rest) = remaining.split_at(out.len());
                out.copy_from_slice(next);
                remaining = rest;
            },
            hash,
            verify_parent,
        )
    };
    let expected = prove_renewal(&body, hash, verify_parent).unwrap();
    assert_eq!(stream(&body), Ok(expected));
    for end in 0..body.len() {
        assert!(stream(&body[..end]).is_err(), "accepted truncated witness at {end}");
    }
    let mut trailing = body;
    trailing.push(0);
    assert_eq!(stream(&trailing), Err("renewal has trailing data"));
    assert_eq!(stream(&witness(1, 5)), Err("wrong assumption"));
    assert_eq!(stream(&witness(2, 5)), Err("wrong managed ColorRoot status"));
    assert_eq!(stream(&witness(0, 6)), Err("incorrect proof companion batch slot"));
    assert_eq!(
        prove_renewal(&witness(1, 5), hash, verify_parent),
        Err("wrong assumption")
    );
    assert_eq!(
        prove_renewal(&witness(2, 5), hash, verify_parent),
        Err("wrong managed ColorRoot status"),
    );
    assert_eq!(
        prove_renewal(&witness(0, 6), hash, verify_parent),
        Err("incorrect proof companion batch slot"),
    );
}
