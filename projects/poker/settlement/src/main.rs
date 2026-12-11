//! Generate a deterministic, verified hand for the fixed-graph BSV replay.
//! Every key and RNG seed here is public fixture data.

use std::{io, time::Instant};

use ark_ec::AffineRepr;
use ark_ff::UniformRand;
use ark_secp256k1::{Affine, Fr};
use ark_serialize::CanonicalSerialize;
use k256::ecdsa::{
    Signature, SigningKey,
    signature::{Signer, hazmat::PrehashSigner},
};
use mosaic_poker_rules::{
    Action, ActionEnvelope, EvidenceRequest, EvidenceVerifier, FundingOutpoint, HandTerms, Network,
    Participant, Phase, RULES_PROFILE, RejectExternalEvidence, SignedHand, Terms,
};
use poker_privacy::{
    ActivationView, BoardShares, Error, ExitBundle, Hash, Identity, LocalKey, PreparedHand,
    ProtectedState, Registration, SEATS, Share, ShuffleStep, SignatureBytes, Street, Transcript,
    make_key,
};
use rand::{SeedableRng, rngs::StdRng};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    fund_txid: String,
    payout_scripts: [String; SEATS],
    state_outpoints: Option<Vec<String>>,
    raise_totals: Option<Vec<u64>>,
    preflop_totals: Option<Vec<u64>>,
    reveal_vectors: Option<bool>,
    funded_flop: Option<FundedFlop>,
    board_mesh_setup: Option<bool>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct FundedFlop {
    total: u64,
    board_outpoint: Option<String>,
    turn_outpoint: Option<String>,
    river_outpoint: Option<String>,
}

struct Current(Option<ProtectedState>);

impl ActivationView for Current {
    fn current_protected(&self) -> Option<ProtectedState> {
        self.0
    }
}

struct BoardCard {
    slot: u8,
    shares: BoardShares,
}

enum Evidence<'a> {
    None,
    Exit(&'a ExitBundle),
    Board(&'a [BoardCard]),
}

impl Evidence<'_> {
    fn bytes(&self) -> Vec<u8> {
        let mut bytes = Vec::new();
        match self {
            Self::None => {}
            Self::Exit(packet) => {
                bytes.push(1);
                encode_exit(&mut bytes, packet);
            }
            Self::Board(cards) => {
                bytes.extend([2, cards.len() as u8]);
                for card in *cards {
                    bytes.extend([card.slot, card.shares.broadcast.len() as u8]);
                    for share in &card.shares.broadcast {
                        encode_share(&mut bytes, share);
                    }
                    bytes.push(card.shares.exits.len() as u8);
                    for packet in &card.shares.exits {
                        encode_exit(&mut bytes, packet);
                    }
                }
            }
        }
        bytes
    }
}

fn encode_share(out: &mut Vec<u8>, share: &Share) {
    out.extend([share.sender, share.slot]);
    out.extend(&(share.token.len() as u16).to_be_bytes());
    out.extend(&share.token);
    out.extend(&(share.proof.len() as u16).to_be_bytes());
    out.extend(&share.proof);
}

fn encode_exit(out: &mut Vec<u8>, packet: &ExitBundle) {
    out.extend([
        packet.sender,
        street_code(packet.street),
        packet.shares.len() as u8,
    ]);
    for share in &packet.shares {
        encode_share(out, share);
    }
}

fn street_code(street: Street) -> u8 {
    match street {
        Street::Preflop => 0,
        Street::Flop => 1,
        Street::Turn => 2,
        Street::River => 3,
    }
}

struct Verify<'a> {
    hand: &'a PreparedHand,
    view: &'a Current,
    evidence: Evidence<'a>,
}

impl EvidenceVerifier for Verify<'_> {
    fn verify(&self, request: EvidenceRequest<'_>) -> Result<(), String> {
        let digest: Hash = Sha256::digest(self.evidence.bytes()).into();
        if digest != request.evidence_id {
            return Err("evidence digest mismatch".into());
        }
        match (&request.action.move_, &self.evidence) {
            (Action::FoldAndRelease { slots }, Evidence::Exit(packet)) => {
                if request.action.seat != Some(packet.sender)
                    || !packet
                        .shares
                        .iter()
                        .map(|share| share.slot)
                        .eq(slots.iter().copied())
                {
                    return Err("exit packet does not match the signed action".into());
                }
                self.hand
                    .verify_exit(packet, self.view)
                    .map_err(|error| format!("exit proof: {error}"))
            }
            (Action::RevealBoard { cards }, Evidence::Board(proofs)) => {
                if request.state.phase != Phase::Board
                    || request.state.street != 0
                    || !proofs.iter().map(|card| card.slot).eq([13, 14, 15])
                {
                    return Err("expected the exact flop slots".into());
                }
                let opened = proofs
                    .iter()
                    .map(|card| {
                        self.hand
                            .open_board(Street::Flop, card.slot, &card.shares, self.view)
                            .map_err(|error| format!("board proof: {error}"))
                    })
                    .collect::<Result<Vec<_>, _>>()?;
                if opened != *cards {
                    return Err("public proof opened different cards".into());
                }
                Ok(())
            }
            _ => Err("evidence has no matching authorized action".into()),
        }
    }
}

#[derive(Serialize)]
struct PlannedStep {
    action: ActionEnvelope,
    signing_bytes: String,
    after: String,
    remaining_sats: u64,
    paid_sats: Vec<u64>,
    public_evidence: String,
}

fn identity_signature(identity: &SigningKey, hash: &Hash) -> Result<SignatureBytes, Error> {
    let signature: Signature = identity
        .sign_prehash(hash)
        .map_err(|_| Error::IdentitySignature)?;
    Ok(signature.to_bytes().into())
}

// Hex-encoded public registration and shuffle transcripts for the process replay.
#[derive(Deserialize, Serialize)]
struct BoardMeshSetup {
    hand_id: Hash,
    rules: Hash,
    roster: [String; SEATS],
    registrations: [(String, String, String); SEATS],
    shuffles: Vec<(u8, String, String, String)>,
}

struct PreparedFixture {
    hand: PreparedHand,
    local: [LocalKey; SEATS],
    public_keys: [String; SEATS],
    deck_wire: Vec<u8>,
}

fn privacy_terms(hand_id: Hash, rules: Hash, roster: [Identity; SEATS]) -> poker_privacy::HandTerms {
    let network = Sha256::digest(b"poker-bsv-offline-fixture-v1").into();
    poker_privacy::HandTerms::new(network, hand_id, rules, roster, [1, 2, 3, 4, 5, 0]).unwrap()
}

fn setup_rng(hand_id: Hash, purpose: u8, seat: u8) -> StdRng {
    let mut hash = Sha256::new();
    hash.update(hand_id);
    hash.update([purpose, seat]);
    StdRng::from_seed(hash.finalize().into())
}

fn prepare(
    hand: &SignedHand,
    terms: &Terms,
    keys: &[SigningKey; SEATS],
    roster: [Identity; SEATS],
    export_setup: bool,
) -> PreparedFixture {
    let hand_id = hex::decode(hand.hand_id()).unwrap().try_into().unwrap();
    let rules = Sha256::digest(serde_json::to_vec(terms).unwrap()).into();
    let make_terms = || privacy_terms(hand_id, rules, roster);
    let (local, registrations): (Vec<_>, Vec<_>) = keys
        .iter()
        .enumerate()
        .map(|(seat, signer)| {
            make_key(
                &make_terms(),
                seat as u8,
                &mut setup_rng(hand_id, 1, seat as u8),
                |hash| identity_signature(signer, hash),
            )
            .unwrap()
        })
        .unzip();
    let registrations: [_; SEATS] = registrations.try_into().unwrap();
    let public_keys = std::array::from_fn(|seat| hex::encode(&registrations[seat].public_key));
    let local: [LocalKey; SEATS] = local.try_into().ok().unwrap();
    let mut peer = Transcript::new(make_terms(), &registrations).unwrap();
    let mut deck_wire = Vec::new();
    let mut shuffles = Vec::new();
    for (seat, signer) in keys.iter().enumerate() {
        let step = peer
            .propose(&local[seat], &mut setup_rng(hand_id, 2, seat as u8), |hash| {
                identity_signature(signer, hash)
            })
            .unwrap();
        peer.apply(&step).unwrap();
        if export_setup {
            shuffles.push((
                step.shuffler,
                hex::encode(&step.encrypted_deck),
                hex::encode(&step.proof),
                hex::encode(step.signature),
            ));
        }
        deck_wire = step.encrypted_deck;
    }
    if export_setup {
        let setup = BoardMeshSetup {
            hand_id,
            rules,
            roster: roster.map(hex::encode),
            registrations: registrations.map(|registration| {
                (
                    hex::encode(registration.public_key),
                    hex::encode(registration.proof),
                    hex::encode(registration.signature),
                )
            }),
            shuffles,
        };
        println!("{}", serde_json::to_string(&setup).unwrap());
    }
    PreparedFixture {
        hand: peer.prepare().unwrap(),
        local,
        public_keys,
        deck_wire,
    }
}

fn verify_mesh_setup(setup: &BoardMeshSetup) -> (PreparedHand, Vec<u8>) {
    let roster = setup
        .roster
        .each_ref()
        .map(|wire| hex::decode(wire).unwrap().try_into().unwrap());
    let terms = || privacy_terms(setup.hand_id, setup.rules, roster);
    let registrations = setup
        .registrations
        .each_ref()
        .map(|(key, proof, signature)| Registration {
            public_key: hex::decode(key).unwrap(),
            proof: hex::decode(proof).unwrap(),
            signature: hex::decode(signature).unwrap().try_into().unwrap(),
        });
    let mut transcript = Transcript::new(terms(), &registrations).unwrap();
    let mut deck_wire = Vec::new();
    for (shuffler, deck, proof, signature) in &setup.shuffles {
        let step = ShuffleStep {
            shuffler: *shuffler,
            encrypted_deck: hex::decode(deck).unwrap(),
            proof: hex::decode(proof).unwrap(),
            signature: hex::decode(signature).unwrap().try_into().unwrap(),
        };
        transcript.apply(&step).unwrap();
        deck_wire = step.encrypted_deck;
    }
    (transcript.prepare().unwrap(), deck_wire)
}

fn mesh_local_key(setup: &BoardMeshSetup, seat: u8) -> LocalKey {
    let roster = setup
        .roster
        .each_ref()
        .map(|wire| hex::decode(wire).unwrap().try_into().unwrap());
    let terms = privacy_terms(setup.hand_id, setup.rules, roster);
    let signer = SigningKey::from_slice(&[seat + 10; 32]).unwrap();
    make_key(
        &terms,
        seat,
        &mut setup_rng(setup.hand_id, 1, seat),
        |hash| identity_signature(&signer, hash),
    )
    .unwrap()
    .0
}

fn prepare_board_mesh_seat(seat: u8) {
    assert!(usize::from(seat) < SEATS);
    let setup: BoardMeshSetup = serde_json::from_reader(io::stdin().lock()).expect("mesh setup");
    let start = Instant::now();
    let (hand, deck_wire) = verify_mesh_setup(&setup);
    let binding = hand.activation_binding();
    let deck_verified_ms = start.elapsed().as_secs_f64() * 1000.0;
    let start = Instant::now();
    // Only derive this worker's key. These seeds are public and exist solely to
    // reproduce the archived deck and the first proof set byte for byte.
    let local = mesh_local_key(&setup, seat);
    let slots = [
        (13, Street::Flop, 219, 0),
        (14, Street::Flop, 219, SEATS),
        (15, Street::Flop, 219, 2 * SEATS),
        (17, Street::Turn, 220, 0),
        (19, Street::River, 221, 0),
    ];
    let mut rehearsal_outpoint = [0xab; 36];
    rehearsal_outpoint[32..].fill(0);
    let prepared = slots.map(|(slot, street, seed, offset)| {
        let mut rng = StdRng::from_seed([seed; 32]);
        // ziffle 0.1.0 draws one Fr nonce per proof in the legacy fixture.
        for _ in 0..offset + usize::from(seat) {
            let _ = Fr::rand(&mut rng);
        }
        // This fixture computes private cache bytes at an unrelated rehearsal
        // outpoint. Only the Forth gate can send them from the worker.
        let view = Current(Some(ProtectedState {
            binding,
            outpoint: rehearsal_outpoint,
            phase: poker_privacy::Phase::BoardReveal(street),
            fold_actor: None,
            exited_at: [None; SEATS],
        }));
        let share = hand
            .release_board_share(&local, street, slot, &view, &mut rng)
            .unwrap();
        let begin = 66 * usize::from(slot);
        serde_json::json!({"slot": slot, "sender": seat, "token": hex::encode(share.token),
                           "proof": hex::encode(share.proof),
                           "ciphertext": hex::encode(&deck_wire[begin..begin + 66])})
    });
    let prepare_ms = start.elapsed().as_secs_f64() * 1000.0;
    println!(
        "{}",
        serde_json::json!({
            "hand_id": hex::encode(binding.hand_id), "deck": hex::encode(binding.deck),
            "shares": prepared, "card_encodings": canonical_card_table(), "seat": seat,
            "verify_deck_ms": deck_verified_ms, "precompute_ms": prepare_ms,
        })
    );
}

#[derive(Deserialize)]
struct MeshShowdown {
    setup: BoardMeshSetup,
    point: String,
    shares: Option<Vec<Vec<MeshShare>>>,
}

#[derive(Deserialize, Serialize)]
struct MeshShare(u8, u8, String, String);

impl From<MeshShare> for Share {
    fn from(wire: MeshShare) -> Share {
        Self {
            sender: wire.0,
            slot: wire.1,
            token: hex::decode(wire.2).unwrap(),
            proof: hex::decode(wire.3).unwrap(),
        }
    }
}

fn mesh_showdown(seat: Option<u8>) {
    let MeshShowdown {
        setup,
        point,
        shares,
    } = serde_json::from_reader(io::stdin().lock()).expect("showdown fixture");
    let (hand, _) = verify_mesh_setup(&setup);
    let state = ProtectedState {
        binding: hand.activation_binding(),
        outpoint: wire_outpoint(&point),
        phase: poker_privacy::Phase::Showdown,
        fold_actor: None,
        exited_at: [None; SEATS],
    };
    let view = Current(Some(state));
    let slots = (0..SEATS as u8)
        .flat_map(|owner| hand.hole_slots(owner).unwrap().map(|slot| (owner, slot)));
    if let Some(seat) = seat {
        assert!(usize::from(seat) < SEATS && shares.is_none());
        let local = mesh_local_key(&setup, seat);
        let mut seed = Sha256::new();
        seed.update(b"poker-405-showdown-public-fixture");
        seed.update(setup.hand_id);
        seed.update(state.outpoint);
        seed.update([seat]);
        let mut rng = StdRng::from_seed(seed.finalize().into());
        let early = Current(Some(ProtectedState {
            phase: poker_privacy::Phase::Betting(Street::River),
            ..state
        }));
        let output: Vec<_> = slots
            .map(|(owner, slot)| {
                assert_eq!(
                    hand.release_showdown_share(&local, owner, slot, &early, &mut rng),
                    Err(Error::Release)
                );
                let share = hand
                    .release_showdown_share(&local, owner, slot, &view, &mut rng)
                    .unwrap();
                MeshShare(
                    seat,
                    slot,
                    hex::encode(share.token),
                    hex::encode(share.proof),
                )
            })
            .collect();
        println!("{}", serde_json::to_string(&output).unwrap());
    } else {
        let shares = shares.expect("showdown shares");
        assert_eq!(shares.len(), SEATS * 2);
        let cards: Vec<_> = slots
            .zip(shares)
            .enumerate()
            .map(|(index, ((owner, slot), wires))| {
                let mut packets: Vec<Share> = wires.into_iter().map(Into::into).collect();
                let opened = hand
                    .open_showdown_hole(owner, slot, &packets, &view)
                    .unwrap();
                if index == 0 {
                    let mut wrong = state;
                    wrong.outpoint[0] ^= 1;
                    assert_eq!(
                        hand.open_showdown_hole(owner, slot, &packets, &Current(Some(wrong))),
                        Err(Error::ShareProof)
                    );
                    assert_eq!(
                        hand.open_showdown_hole(owner, slot, &packets[..SEATS - 1], &view),
                        Err(Error::ShareSet)
                    );
                    assert_eq!(
                        hand.open_showdown_hole(owner, slot + 1, &packets, &view),
                        Err(Error::Release)
                    );
                    let mut duplicate = packets.clone();
                    duplicate[1] = duplicate[0].clone();
                    assert_eq!(
                        hand.open_showdown_hole(owner, slot, &duplicate, &view),
                        Err(Error::ShareSet)
                    );
                    packets[0].proof[66] ^= 1;
                    assert_eq!(
                        hand.open_showdown_hole(owner, slot, &packets, &view),
                        Err(Error::ShareProof)
                    );
                }
                opened
            })
            .collect();
        println!(
            "{}",
            serde_json::json!({"holes": cards, "proofs": SEATS * SEATS * 2,
            "rejected": ["wrong-outpoint", "missing-seat", "wrong-owner-slot", "duplicate-seat", "changed-response"]})
        );
    }
}

fn export_board_vectors(fixture: &PreparedFixture, fund: &str) {
    let binding = fixture.hand.activation_binding();
    let view = Current(Some(ProtectedState {
        binding,
        outpoint: wire_outpoint(fund),
        phase: poker_privacy::Phase::BoardReveal(Street::Flop),
        fold_actor: None,
        exited_at: [None; SEATS],
    }));
    let mut rng = StdRng::from_seed([211; 32]);
    let samples = [13, 13, 14].map(|slot| {
        let broadcast = fixture.local.iter().map(|key| {
            fixture.hand.release_board_share(key, Street::Flop, slot, &view, &mut rng).unwrap()
        }).collect();
        let shares = BoardShares { broadcast, exits: Vec::new() };
        let card = fixture.hand.open_board(Street::Flop, slot, &shares, &view).unwrap();
        let encoded = shares.broadcast.iter().map(|share| serde_json::json!({
            "sender": share.sender, "token": hex::encode(&share.token), "proof": hex::encode(&share.proof),
        })).collect::<Vec<_>>();
        let start = 66 * usize::from(slot);
        serde_json::json!({"slot": slot, "card": card, "shares": encoded,
                           "ciphertext": hex::encode(&fixture.deck_wire[start..start + 66])})
    });
    println!(
        "{}",
        serde_json::json!({"hand_id": hex::encode(binding.hand_id), "fund_outpoint": fund,
        "terms": hex::encode(binding.terms), "deck": hex::encode(binding.deck),
        "public_keys": fixture.public_keys, "samples": samples, "card_encodings": canonical_card_table()})
    );
}

fn canonical_card_table() -> Vec<String> {
    // Reproduce the pinned Ziffle 0.1.0 canonical card table independently.
    let mut card_rng = StdRng::from_seed(Sha256::digest(b"CARDS-V1").into());
    (0..poker_privacy::CARDS)
        .map(|_| {
            let point = Affine::from(Affine::generator() * Fr::rand(&mut card_rng));
            let mut wire = Vec::new();
            point.serialize_compressed(&mut wire).unwrap();
            hex::encode(wire)
        })
        .collect()
}

fn wire_outpoint(value: &str) -> [u8; 36] {
    let (txid, index) = value.split_once(':').expect("txid:vout");
    let mut out = [0; 36];
    let hash = hex::decode(txid).unwrap();
    out[..32].copy_from_slice(&hash);
    out[..32].reverse();
    out[32..].copy_from_slice(&index.parse::<u32>().unwrap().to_le_bytes());
    out
}

fn sign_action(
    hand: &SignedHand,
    keys: &[SigningKey; SEATS],
    seat: Option<u8>,
    move_: Action,
    evidence: &[u8],
) -> ActionEnvelope {
    let digest = (!evidence.is_empty()).then(|| hex::encode(Sha256::digest(evidence)));
    let mut action = hand
        .next_action(seat, move_, digest)
        .expect("fixture action");
    if let Some(seat) = seat {
        let signature: Signature = keys[usize::from(seat)].sign(&action.signing_bytes());
        action.signature = Some(hex::encode(signature.to_bytes()));
    }
    action
}

fn play_preflop(
    hand: &mut SignedHand,
    keys: &[SigningKey; SEATS],
    total: u64,
) -> Vec<serde_json::Value> {
    let moves = std::iter::once(Action::RaiseTo { total }).chain((1..SEATS).map(|_| Action::Call));
    let steps = moves
        .map(|move_| {
            let action = sign_action(hand, keys, hand.state().obligor(), move_, &[]);
            let step = hand.apply(&action, &RejectExternalEvidence).unwrap();
            serde_json::json!({"action": action, "state": step.state})
        })
        .collect();
    assert_eq!(hand.state().phase, Phase::Board);
    steps
}

fn export_preflop(terms: &HandTerms, keys: &[SigningKey; SEATS], totals: Vec<u64>) {
    let hand = SignedHand::open(terms.clone()).unwrap();
    let outcomes = totals
        .into_iter()
        .map(|total| {
            let mut hand = SignedHand::open(terms.clone()).unwrap();
            let transitions = play_preflop(&mut hand, keys, total);
            serde_json::json!({"total": total, "transitions": transitions})
        })
        .collect::<Vec<_>>();
    println!(
        "{}",
        serde_json::json!({"hand_id": hand.hand_id(), "initial": hand.state(), "outcomes": outcomes})
    );
}

fn export_funded_flop(
    terms: &HandTerms,
    keys: &[SigningKey; SEATS],
    fixture: &PreparedFixture,
    request: FundedFlop,
) {
    const FLOP_SLOTS: [u8; 3] = [13, 14, 15];
    let binding = fixture.hand.activation_binding();
    let mut hand = SignedHand::open(terms.clone()).unwrap();
    let initial = serde_json::to_value(hand.state()).unwrap();
    let transitions = play_preflop(&mut hand, keys, request.total);
    let statements = FLOP_SLOTS.map(|slot| {
        let start = 66 * usize::from(slot);
        serde_json::json!({"slot": slot, "ciphertext": hex::encode(&fixture.deck_wire[start..start + 66])})
    });
    let proofs = request.board_outpoint.map(|outpoint| {
        let view = Current(Some(ProtectedState {
            binding,
            outpoint: wire_outpoint(&outpoint),
            phase: poker_privacy::Phase::BoardReveal(Street::Flop),
            fold_actor: None,
            exited_at: [None; SEATS],
        }));
        let mut rng = StdRng::from_seed([219; 32]);
        let samples: Vec<_> = (0..2).map(|_| {
            let board = FLOP_SLOTS.map(|slot| {
                let broadcast = fixture.local.iter().map(|key| fixture.hand
                    .release_board_share(key, Street::Flop, slot, &view, &mut rng).unwrap()).collect();
                BoardCard { slot, shares: BoardShares { broadcast, exits: Vec::new() } }
            });
            let cards = board.iter().map(|sample| fixture.hand
                .open_board(Street::Flop, sample.slot, &sample.shares, &view).unwrap()).collect();
            let mut hand = SignedHand::open(terms.clone()).unwrap();
            play_preflop(&mut hand, keys, request.total);
            let evidence = Evidence::Board(&board);
            let action = sign_action(&hand, keys, hand.state().obligor(), Action::RevealBoard { cards }, &evidence.bytes());
            let step = hand.apply(&action, &Verify { hand: &fixture.hand, view: &view, evidence }).unwrap();
            let shares: Vec<_> = board.iter().map(|sample| {
                sample.shares.broadcast.iter().map(|share| serde_json::json!({
                    "sender": share.sender, "token": hex::encode(&share.token), "proof": hex::encode(&share.proof),
                })).collect::<Vec<_>>()
            }).collect();
                let checks: Vec<_> = if step.state.phase == Phase::Betting {
                    (0..SEATS).map(|_| {
                        let check = sign_action(&hand, keys, hand.state().obligor(), Action::Check, &[]);
                        let next = hand.apply(&check, &RejectExternalEvidence).unwrap();
                        serde_json::json!({"action": check, "state": next.state})
                    }).collect()
                } else {
                    Vec::new()
                };
                assert_eq!(hand.state().phase, Phase::Board);
                serde_json::json!({"action": action, "state": step.state, "shares": shares, "checks": checks})
        }).collect();
        serde_json::json!({"outpoint": outpoint, "samples": samples})
    });
    let (turn_statement, turn) = export_single_board(fixture, Street::Turn, 17, 220, request.turn_outpoint);
    let (river_statement, river) = export_single_board(fixture, Street::River, 19, 221, request.river_outpoint);
    println!(
        "{}",
        serde_json::json!({"hand_id": hand.hand_id(), "initial": initial, "transitions": transitions,
        "terms": hex::encode(binding.terms), "deck": hex::encode(binding.deck), "public_keys": fixture.public_keys,
        "card_encodings": canonical_card_table(), "statements": statements, "reveals": proofs, "turn_statement": turn_statement, "turn": turn,
        "river_statement": river_statement, "river": river})
    );
}

fn export_single_board(
    fixture: &PreparedFixture,
    street: Street,
    slot: u8,
    seed: u8,
    outpoint: Option<String>,
) -> (serde_json::Value, Option<serde_json::Value>) {
    let start = 66 * usize::from(slot);
    let statement = serde_json::json!({"slot": slot, "ciphertext": hex::encode(&fixture.deck_wire[start..start + 66])});
    let reveal = outpoint.map(|outpoint| {
        let view = Current(Some(ProtectedState {
            binding: fixture.hand.activation_binding(),
            outpoint: wire_outpoint(&outpoint),
            phase: poker_privacy::Phase::BoardReveal(street),
            fold_actor: None,
            exited_at: [None; SEATS],
        }));
        let mut rng = StdRng::from_seed([seed; 32]);
        let broadcast = fixture.local.iter().map(|key| fixture.hand
            .release_board_share(key, street, slot, &view, &mut rng).unwrap()).collect();
        let shares = BoardShares { broadcast, exits: Vec::new() };
        let card = fixture.hand.open_board(street, slot, &shares, &view).unwrap();
        let encoded = shares.broadcast.iter().map(|share| serde_json::json!({
            "sender": share.sender, "token": hex::encode(&share.token), "proof": hex::encode(&share.proof),
        })).collect::<Vec<_>>();
        serde_json::json!({"outpoint": outpoint, "card": card, "shares": encoded})
    });
    (statement, reveal)
}

fn main() {
    let mut arguments = std::env::args().skip(1);
    if let Some(option) = arguments.next() {
        if option == "--verify-mesh-showdown" {
            assert!(arguments.next().is_none());
            return mesh_showdown(None);
        }
        let seat = arguments
            .next()
            .expect("fixture seat")
            .parse()
            .expect("numeric fixture seat");
        assert!(arguments.next().is_none());
        match option.as_str() {
            "--board-mesh-seat" => return prepare_board_mesh_seat(seat),
            "--showdown-mesh-seat" => return mesh_showdown(Some(seat)),
            _ => panic!("unknown fixture command"),
        }
    }
    let request: Request = serde_json::from_reader(io::stdin().lock()).expect("fixture request");
    let keys = std::array::from_fn(|seat| SigningKey::from_slice(&[seat as u8 + 10; 32]).unwrap());
    let roster: [Identity; SEATS] = std::array::from_fn(|seat| {
        keys[seat]
            .verifying_key()
            .to_encoded_point(true)
            .as_bytes()
            .try_into()
            .unwrap()
    });
    let terms = Terms {
        button: 0,
        small_blind: 1_000,
        big_blind: 2_000,
        buy_ins: vec![10_000; SEATS],
        bonds: vec![250_000; SEATS],
        fee_reserves: vec![0; SEATS],
    };
    let signed_terms = HandTerms {
        profile: RULES_PROFILE.into(),
        network: Network::Mainnet,
        table_id: hex::encode([35; 32]),
        hand_nonce: hex::encode([36; 32]),
        funding: FundingOutpoint {
            txid: request.fund_txid.clone(),
            vout: 0,
        },
        proof_profile: poker_privacy::PROFILE.into(),
        settlement_policy: if request.funded_flop.is_some() {
            "funded-flop-fixture-v1"
        } else {
            "precommitted-fixture-v1"
        }
        .into(),
        roster: roster
            .iter()
            .zip(request.payout_scripts)
            .map(|(key, payout_script)| Participant {
                identity_key: hex::encode(key),
                payout_script,
            })
            .collect(),
        terms: terms.clone(),
    };
    let mut hand = SignedHand::open(signed_terms.clone()).unwrap();
    if let Some(totals) = request.preflop_totals {
        export_preflop(&signed_terms, &keys, totals);
        return;
    }
    if let Some(totals) = request.raise_totals {
        let outcomes = totals
            .into_iter()
            .map(|total| {
                let mut candidate = SignedHand::open(signed_terms.clone()).unwrap();
                let seat = candidate.state().obligor();
                let action = sign_action(&candidate, &keys, seat, Action::RaiseTo { total }, &[]);
                match candidate.apply(&action, &RejectExternalEvidence) {
                    Ok(step) => {
                        serde_json::json!({"total": total, "action": action, "state": step.state})
                    }
                    Err(error) => serde_json::json!({"total": total, "error": error}),
                }
            })
            .collect::<Vec<_>>();
        println!(
            "{}",
            serde_json::json!({"hand_id": hand.hand_id(), "outcomes": outcomes})
        );
        return;
    }
    let fund = format!("{}:0", request.fund_txid);
    let export_setup = request.board_mesh_setup == Some(true);
    let prepared = prepare(&hand, &terms, &keys, roster, export_setup);
    if export_setup {
        assert!(request.funded_flop.is_some(), "mesh requires funded fixture terms");
        return;
    }
    if let Some(flop) = request.funded_flop {
        export_funded_flop(&signed_terms, &keys, &prepared, flop);
        return;
    }
    if request.reveal_vectors == Some(true) {
        export_board_vectors(&prepared, &fund);
        return;
    }
    let PreparedFixture {
        hand: privacy,
        local,
        ..
    } = prepared;
    let mut rng = StdRng::from_seed([201; 32]);
    let activation = request
        .state_outpoints
        .as_ref()
        .map_or(fund.as_str(), |points| points[0].as_str());
    let private = Current(Some(ProtectedState {
        binding: privacy.activation_binding(),
        outpoint: wire_outpoint(activation),
        phase: poker_privacy::Phase::PrivateDeal,
        fold_actor: None,
        exited_at: [None; SEATS],
    }));
    let mut holes_opened = 0;
    for (owner, key) in local.iter().enumerate() {
        for slot in privacy.hole_slots(owner as u8).unwrap() {
            let shares = local
                .iter()
                .enumerate()
                .filter(|(seat, _)| *seat != owner)
                .map(|(_, sender)| {
                    privacy
                        .release_hole_share(sender, owner as u8, slot, &private, &mut rng)
                        .unwrap()
                })
                .collect::<Vec<_>>();
            privacy
                .open_owned_hole(key, slot, &shares, &private, &mut rng)
                .unwrap();
            holes_opened += 1;
        }
    }
    let mut steps = Vec::new();
    let mut retired = Vec::<ExitBundle>::new();
    let mut rejected = Vec::new();
    let mut checked_outpoints = Vec::new();
    let initial = hand.state_hash().to_owned();
    while hand.state().phase != Phase::Closed {
        assert!(steps.len() < 24, "fixture must reach settlement");
        let seat = hand.state().obligor();
        let street = if hand.state().street == 0 {
            Street::Preflop
        } else {
            Street::Flop
        };
        let phase = match hand.state().phase {
            Phase::Board => poker_privacy::Phase::BoardReveal(Street::Flop),
            _ => poker_privacy::Phase::Betting(street),
        };
        let mut exited_at = [None; SEATS];
        for packet in &retired {
            exited_at[usize::from(packet.sender)] = Some(packet.street);
        }
        let outpoint = request
            .state_outpoints
            .as_ref()
            .map_or(fund.as_str(), |points| points[steps.len()].as_str());
        checked_outpoints.push(outpoint.to_string());
        let view = Current(Some(ProtectedState {
            binding: privacy.activation_binding(),
            outpoint: wire_outpoint(outpoint),
            phase,
            fold_actor: seat,
            exited_at,
        }));
        let mut exit = None;
        let mut board = Vec::new();
        let (move_, evidence) = match hand.state().phase {
            Phase::Ready => (Action::Settle, Evidence::None),
            Phase::Betting if steps.is_empty() || street == Street::Flop => {
                let actor = usize::from(seat.unwrap());
                let packet = privacy
                    .prepare_exit(&local[actor], street, &view, &mut rng)
                    .unwrap();
                let slots = packet.shares.iter().map(|share| share.slot).collect();
                exit = Some(packet);
                (
                    Action::FoldAndRelease { slots },
                    Evidence::Exit(exit.as_ref().unwrap()),
                )
            }
            Phase::Betting if seat == Some(2) => (Action::Check, Evidence::None),
            Phase::Betting => (Action::Call, Evidence::None),
            Phase::Board => {
                for slot in [13, 14, 15] {
                    let broadcast = local
                        .iter()
                        .enumerate()
                        .filter(|(index, _)| exited_at[*index].is_none())
                        .map(|(_, key)| {
                            privacy
                                .release_board_share(key, Street::Flop, slot, &view, &mut rng)
                                .unwrap()
                        })
                        .collect();
                    board.push(BoardCard {
                        slot,
                        shares: BoardShares {
                            broadcast,
                            exits: retired.clone(),
                        },
                    });
                }
                let cards = board
                    .iter()
                    .map(|card| {
                        privacy
                            .open_board(Street::Flop, card.slot, &card.shares, &view)
                            .unwrap()
                    })
                    .collect();
                (Action::RevealBoard { cards }, Evidence::Board(&board))
            }
            phase => panic!("unexpected fixture phase: {phase:?}"),
        };
        if steps.is_empty() {
            let mut wrong = exit.as_ref().unwrap().clone();
            let expected_slot = wrong.shares[0].slot;
            wrong.shares[0] = wrong.shares[1].clone();
            wrong.shares[0].slot = expected_slot;
            let evidence = Evidence::Exit(&wrong);
            let bad = sign_action(&hand, &keys, seat, move_.clone(), &evidence.bytes());
            let error = hand
                .apply(
                    &bad,
                    &Verify {
                        hand: &privacy,
                        view: &view,
                        evidence,
                    },
                )
                .unwrap_err();
            assert_eq!(error, "exit proof: ShareProof");
            assert_eq!(hand.state_hash(), initial);
            rejected.push("resigned_wrong_slot_exit_proof");

            let evidence = Evidence::Exit(exit.as_ref().unwrap());
            let action = sign_action(&hand, &keys, seat, move_.clone(), &evidence.bytes());
            let error = hand
                .apply(
                    &action,
                    &Verify {
                        hand: &privacy,
                        view: &Current(None),
                        evidence,
                    },
                )
                .unwrap_err();
            assert_eq!(error, "exit proof: Activation");
            assert_eq!(hand.state_hash(), initial);
            rejected.push("unverified_protected_state");
        }
        if let Action::RevealBoard { cards } = &move_ {
            let before = hand.state_hash().to_owned();
            let mut wrong_cards = cards.clone();
            wrong_cards[0] = (0..52).find(|card| !cards.contains(card)).unwrap();
            let evidence = Evidence::Board(&board);
            let signed = sign_action(
                &hand,
                &keys,
                seat,
                Action::RevealBoard { cards: wrong_cards },
                &evidence.bytes(),
            );
            let error = hand
                .apply(
                    &signed,
                    &Verify {
                        hand: &privacy,
                        view: &view,
                        evidence,
                    },
                )
                .unwrap_err();
            assert_eq!(error, "public proof opened different cards");
            assert_eq!(hand.state_hash(), before);
            rejected.push("resigned_cards_inconsistent_with_valid_board_proof");
        }
        let bytes = evidence.bytes();
        let action = sign_action(&hand, &keys, seat, move_, &bytes);
        let signing_bytes = hex::encode(action.signing_bytes());
        let step = hand
            .apply(
                &action,
                &Verify {
                    hand: &privacy,
                    view: &view,
                    evidence,
                },
            )
            .unwrap();
        steps.push(PlannedStep {
            action,
            signing_bytes,
            after: step.state_hash,
            remaining_sats: step.state.escrow(),
            paid_sats: step
                .paid_now
                .iter()
                .map(|payment| payment.total())
                .collect(),
            public_evidence: hex::encode(bytes),
        });
        if let Some(exit) = exit {
            retired.push(exit);
        }
    }
    if let Some(points) = request.state_outpoints {
        assert_eq!(points, checked_outpoints);
    }
    assert_eq!(retired.len(), 5);
    assert_eq!(hand.state().board.len(), 3);
    assert_eq!(hand.state().paid_total, 1_560_000);
    println!(
        "{}",
        serde_json::json!({
            "fund_outpoint": fund, "hand_id": hand.hand_id(), "initial": initial,
            "deck": hex::encode(privacy.activation_binding().deck), "steps": steps,
        "verified_outpoints": checked_outpoints, "host_rejections": rejected, "private_cards_verified": holes_opened,
        })
    );
}
