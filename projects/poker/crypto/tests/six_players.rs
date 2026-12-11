use std::{cell::Cell, time::Instant};

use ark_ec::{AffineRepr, CurveGroup};
use ark_ff::UniformRand;
use ark_secp256k1::{Affine, Fr};
use ark_serialize::CanonicalDeserialize;
use k256::ecdsa::{Signature, SigningKey, signature::hazmat::PrehashSigner};
use poker_privacy::{
    ActivationView, BoardShares, CARDS, Error, HandTerms, Hash, Identity, LocalKey, Phase,
    PreparedHand, ProtectedState, Registration, SEATS, SignatureBytes, Street, Transcript,
    make_key,
};
use rand::{SeedableRng, rngs::StdRng};
use sha2::{Digest, Sha256};

const NETWORK: Hash = [3; 32];
const HAND: Hash = [4; 32];
const RULES: Hash = [5; 32];
const DEAL_ORDER: [u8; SEATS] = [2, 3, 4, 5, 0, 1];
const EXPECTED_DECK_HASH: &str = "3e95f2eced25b15c63ad131031d49058a29c3282eef2cfdf38bb1376e225642c";
const EXPECTED_CARD_ORDER: [u8; CARDS] = [
    16, 43, 49, 36, 35, 3, 31, 50, 0, 15, 5, 40, 44, 46, 18, 14, 10, 7, 39, 24, 48, 1, 12, 30, 33,
    11, 9, 38, 6, 29, 21, 45, 32, 27, 19, 25, 37, 17, 28, 20, 23, 41, 22, 8, 13, 2, 51, 42, 4, 26,
    34, 47,
];

struct Current(Cell<Option<ProtectedState>>);

impl ActivationView for Current {
    fn current_protected(&self) -> Option<ProtectedState> {
        self.0.get()
    }
}

fn signer(identity: &SigningKey, hash: &Hash) -> Result<SignatureBytes, Error> {
    let signature: Signature = identity
        .sign_prehash(hash)
        .map_err(|_| Error::IdentitySignature)?;
    Ok(signature.to_bytes().into())
}

fn identities() -> ([SigningKey; SEATS], [Identity; SEATS]) {
    let signing =
        std::array::from_fn(|seat| SigningKey::from_slice(&[seat as u8 + 10; 32]).unwrap());
    let roster = std::array::from_fn(|seat| {
        signing[seat]
            .verifying_key()
            .to_encoded_point(true)
            .as_bytes()
            .try_into()
            .unwrap()
    });
    (signing, roster)
}

fn seed(seat: usize) -> StdRng {
    // Public deterministic test seeds. Production callers must use a private RNG.
    StdRng::from_seed([seat as u8 + 40; 32])
}

fn registrations(
    identity: &[SigningKey; SEATS],
    roster: [Identity; SEATS],
) -> ([LocalKey; SEATS], [Registration; SEATS]) {
    let terms = HandTerms::new(NETWORK, HAND, RULES, roster, DEAL_ORDER).unwrap();
    let (local, registered): (Vec<_>, Vec<_>) = identity
        .iter()
        .enumerate()
        .map(|(seat, key)| {
            make_key(&terms, seat as u8, &mut seed(seat), |hash| {
                signer(key, hash)
            })
            .unwrap()
        })
        .unzip();
    (
        local.try_into().ok().unwrap(),
        registered.try_into().unwrap(),
    )
}

fn current(hand: &PreparedHand, phase: Phase) -> ProtectedState {
    ProtectedState {
        binding: hand.activation_binding(),
        outpoint: [9; 36],
        phase,
        fold_actor: None,
        exited_at: [None; SEATS],
    }
}

fn candidate(roster: [Identity; SEATS], registration: &[Registration; SEATS]) -> Transcript {
    Transcript::new(
        HandTerms::new(NETWORK, HAND, RULES, roster, DEAL_ORDER).unwrap(),
        registration,
    )
    .unwrap()
}

/// Reference arithmetic independent of the wrapper and the ziffle reveal API.
/// Test secrets are derived directly from the public vector seeds.
fn independently_open_entire_deck(encrypted_deck: &[u8]) -> [u8; CARDS] {
    let mut source = encrypted_deck;
    let ciphertexts = <[(Affine, Affine); CARDS]>::deserialize_compressed(&mut source).unwrap();
    assert!(source.is_empty());
    let joint_secret: Fr = (0..SEATS).map(|seat| Fr::rand(&mut seed(seat))).sum();
    let mut card_rng = StdRng::from_seed(Sha256::digest(b"CARDS-V1").into());
    let canonical: [Affine; CARDS] =
        std::array::from_fn(|_| (Affine::generator() * Fr::rand(&mut card_rng)).into_affine());
    let revealed: [u8; CARDS] = ciphertexts.map(|(first, second)| {
        let point = (second.into_group() - first * joint_secret).into_affine();
        canonical
            .iter()
            .position(|candidate| candidate == &point)
            .unwrap() as u8
    });
    let mut sorted = revealed;
    sorted.sort_unstable();
    assert_eq!(sorted, std::array::from_fn(|index| index as u8));
    revealed
}

#[test]
fn registrations_require_current_hand_canonical_keys_and_proofs() {
    let (identity, roster) = identities();
    let (_, keys) = registrations(&identity, roster);
    let verify = |keys: &[Registration; SEATS]| {
        Transcript::new(
            HandTerms::new(NETWORK, HAND, RULES, roster, DEAL_ORDER).unwrap(),
            keys,
        )
    };
    assert!(verify(&keys).is_ok());

    let mut bad = keys.clone();
    bad[0].public_key.fill(0xff);
    assert_eq!(verify(&bad).err(), Some(Error::Encoding));

    let mut bad = keys.clone();
    bad[0].public_key = bad[1].public_key.clone();
    bad[0].proof = bad[1].proof.clone();
    assert!(verify(&bad).is_err());

    let mut bad = keys.clone();
    bad[0].proof[33..].fill(0xff);
    assert_eq!(verify(&bad).err(), Some(Error::Encoding));

    let old = HandTerms::new(NETWORK, [77; 32], RULES, roster, DEAL_ORDER).unwrap();
    assert_eq!(
        Transcript::new(old, &keys).err(),
        Some(Error::IdentitySignature)
    );
    let mut bad = keys.clone();
    bad.swap(0, 1);
    assert_eq!(verify(&bad).err(), Some(Error::IdentitySignature));
}

#[test]
fn six_peers_shuffle_deal_open_and_release() {
    let (identity, roster) = identities();
    let (local, registered) = registrations(&identity, roster);
    let mut peers: [Transcript; SEATS] = std::array::from_fn(|_| candidate(roster, &registered));
    assert_eq!(
        candidate(roster, &registered).prepare().err(),
        Some(Error::IncompleteShuffle)
    );

    let mut generation_micros = Vec::new();
    let mut verification_micros = Vec::new();
    let mut final_deck = Vec::new();
    let mut shuffle_proof_bytes = 0;
    for seat in 0..SEATS {
        let mut shuffle_rng = StdRng::from_seed([seat as u8 + 100; 32]);
        let start = Instant::now();
        let step = peers[seat]
            .propose(&local[seat], &mut shuffle_rng, |hash| {
                signer(&identity[seat], hash)
            })
            .unwrap();
        generation_micros.push(start.elapsed().as_micros());
        if seat == 0 {
            let mut bad = step.clone();
            bad.encrypted_deck[..66].copy_from_slice(&step.encrypted_deck[66..132]);
            assert_eq!(peers[0].apply(&bad), Err(Error::IdentitySignature));
        }
        shuffle_proof_bytes = step.proof.len();
        let start = Instant::now();
        for peer in &mut peers {
            peer.apply(&step).unwrap();
        }
        verification_micros.push(start.elapsed().as_micros());
        assert_eq!(peers[0].apply(&step), Err(Error::ShuffleOrder));
        final_deck = step.encrypted_deck;
    }
    let prepared = peers.map(|peer| peer.prepare().unwrap());
    let hand = &prepared[0];
    let expected = independently_open_entire_deck(&final_deck);
    assert_eq!(hex::encode(Sha256::digest(&final_deck)), EXPECTED_DECK_HASH);
    assert_eq!(expected, EXPECTED_CARD_ORDER);
    assert!(
        prepared
            .iter()
            .all(|peer| peer.activation_binding() == hand.activation_binding())
    );
    assert_eq!(hand.hole_slots(0).unwrap(), [4, 10]);
    assert_eq!(hand.hole_slots(2).unwrap(), [0, 6]);

    let mut reveal_rng = StdRng::from_seed([201; 32]);
    let private = current(hand, Phase::PrivateDeal);
    let view = Current(Cell::new(Some(private)));
    let [first, second] = hand.hole_slots(2).unwrap();
    let start = Instant::now();
    let make_hole = |slot, rng: &mut StdRng| -> Vec<_> {
        local
            .iter()
            .zip(prepared.iter())
            .enumerate()
            .filter(|(seat, _)| *seat != 2)
            .map(|(_, (secret, peer))| {
                peer.release_hole_share(secret, 2, slot, &view, rng)
                    .unwrap()
            })
            .collect()
    };
    let first_shares = make_hole(first, &mut reveal_rng);
    let second_shares = make_hole(second, &mut reveal_rng);
    let hole_share_generation_micros = start.elapsed().as_micros();
    let start = Instant::now();
    for recipient in 0..SEATS {
        for slot in prepared[recipient].hole_slots(recipient as u8).unwrap() {
            let others: Vec<_> = local
                .iter()
                .zip(prepared.iter())
                .enumerate()
                .filter(|(seat, _)| *seat != recipient)
                .map(|(_, (secret, peer))| {
                    peer.release_hole_share(secret, recipient as u8, slot, &view, &mut reveal_rng)
                        .unwrap()
                })
                .collect();
            assert_eq!(
                prepared[recipient]
                    .open_owned_hole(&local[recipient], slot, &others, &view, &mut reveal_rng)
                    .unwrap(),
                expected[usize::from(slot)]
            );
        }
    }
    let all_holes_micros = start.elapsed().as_micros();
    let start = Instant::now();
    assert_eq!(
        hand.open_owned_hole(&local[2], first, &first_shares, &view, &mut reveal_rng)
            .unwrap(),
        expected[usize::from(first)]
    );
    let one_hole_verification_micros = start.elapsed().as_micros();
    assert_eq!(
        hand.open_owned_hole(&local[0], first, &first_shares, &view, &mut reveal_rng),
        Err(Error::Release)
    );
    assert_eq!(
        hand.open_owned_hole(&local[2], first, &first_shares[..4], &view, &mut reveal_rng),
        Err(Error::ShareSet)
    );

    let mut misplaced = first_shares.clone();
    misplaced[0].share = second_shares[0].share.clone();
    misplaced[0].share.slot = first;
    assert_eq!(
        hand.open_owned_hole(&local[2], first, &misplaced, &view, &mut reveal_rng),
        Err(Error::ShareProof)
    );
    let mut wrong_sender = first_shares.clone();
    wrong_sender[0].share.token = first_shares[1].share.token.clone();
    wrong_sender[0].share.proof = first_shares[1].share.proof.clone();
    assert_eq!(
        hand.open_owned_hole(&local[2], first, &wrong_sender, &view, &mut reveal_rng),
        Err(Error::ShareProof)
    );
    let mut invalid_scalar = first_shares.clone();
    invalid_scalar[0].share.proof[66..].fill(0xff);
    assert_eq!(
        hand.open_owned_hole(&local[2], first, &invalid_scalar, &view, &mut reveal_rng),
        Err(Error::Encoding)
    );

    let mut wrong_deck = private;
    wrong_deck.binding.deck[0] ^= 1;
    view.0.set(Some(wrong_deck));
    assert_eq!(
        hand.release_hole_share(&local[0], 2, first, &view, &mut reveal_rng),
        Err(Error::Activation)
    );
    view.0.set(None);
    assert_eq!(
        hand.release_hole_share(&local[0], 2, first, &view, &mut reveal_rng),
        Err(Error::Activation)
    );

    let mut preflop_exit = None;
    for (street, slots) in [
        (Street::Preflop, &[13, 14, 15, 17, 19][..]),
        (Street::Flop, &[17, 19][..]),
        (Street::Turn, &[19][..]),
        (Street::River, &[][..]),
    ] {
        let mut betting = current(hand, Phase::Betting(street));
        betting.fold_actor = Some(0);
        view.0.set(Some(betting));
        let bundle = hand
            .prepare_exit(&local[0], street, &view, &mut reveal_rng)
            .unwrap();
        assert_eq!(
            bundle
                .shares
                .iter()
                .map(|share| share.slot)
                .collect::<Vec<_>>(),
            slots
        );
        hand.verify_exit(&bundle, &view).unwrap();
        assert_eq!(
            hand.prepare_exit(&local[1], street, &view, &mut reveal_rng),
            Err(Error::Release)
        );
        if street == Street::Preflop {
            let mut incomplete = bundle.clone();
            incomplete.shares.pop();
            assert_eq!(hand.verify_exit(&incomplete, &view), Err(Error::ShareSet));
            preflop_exit = Some(bundle);
        }
    }

    for (street, slots) in [
        (Street::Flop, &[13, 14, 15][..]),
        (Street::Turn, &[17][..]),
        (Street::River, &[19][..]),
    ] {
        let mut board = current(hand, Phase::BoardReveal(street));
        board.exited_at[0] = Some(Street::Preflop);
        view.0.set(Some(board));
        for &slot in slots {
            let packets = BoardShares {
                broadcast: local[1..]
                    .iter()
                    .zip(&prepared[1..])
                    .map(|(secret, peer)| {
                        peer.release_board_share(secret, street, slot, &view, &mut reveal_rng)
                            .unwrap()
                    })
                    .collect(),
                exits: vec![preflop_exit.clone().unwrap()],
            };
            assert_eq!(
                hand.open_board(street, slot, &packets, &view).unwrap(),
                expected[usize::from(slot)]
            );
        }
        assert_eq!(
            hand.release_board_share(&local[1], street, 16, &view, &mut reveal_rng),
            Err(Error::Release)
        );
        assert_eq!(
            hand.release_board_share(&local[1], street, 20, &view, &mut reveal_rng),
            Err(Error::Release)
        );
    }

    println!(
        "52-card deck {} and independent order {:?}",
        hex::encode(Sha256::digest(&final_deck)),
        expected
    );
    println!(
        "proof bytes: key {}, shuffle {}, DLEQ {}; deck {}; DLEQ token {}",
        registered[0].proof.len(),
        shuffle_proof_bytes,
        first_shares[0].share.proof.len(),
        final_deck.len(),
        first_shares[0].share.token.len()
    );
    println!(
        "microseconds: six shuffle proof generations {:?}; six batches of peer verification {:?}; ten hole shares {}; 12 freshly dealt holes {}; one hole open including 6 DLEQ checks {}",
        generation_micros,
        verification_micros,
        hole_share_generation_micros,
        all_holes_micros,
        one_hole_verification_micros
    );
}
