//! Local IPC for one seat, including its verified cards for the local console.
use std::io::{self, BufRead, Write};

use ark_ec::AffineRepr;
use ark_ff::UniformRand;
use ark_secp256k1::{Affine, Fr};
use ark_serialize::CanonicalSerialize;
use k256::ecdsa::{Signature, SigningKey, signature::hazmat::PrehashSigner};
use mosaic_poker_rules::{
    FundingOutpoint, HandTerms, Network, Participant, RULES_PROFILE, SignedHand, Terms,
};
use poker_privacy::{
    ActivationView, Error, Hash, HoleShare, LocalKey, Phase, PreparedHand, ProtectedState,
    Registration, SEATS, Share, ShuffleStep, SignatureBytes, Street, Transcript, make_key,
};
use rand::{
    SeedableRng,
    rngs::{OsRng, StdRng},
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;

fn fixed<const N: usize>(wire: &str) -> Result<[u8; N]> {
    hex::decode(wire)?
        .try_into()
        .map_err(|_| "wrong wire length".into())
}

fn ident_sign(key: &SigningKey, hash: &Hash) -> std::result::Result<SignatureBytes, Error> {
    let signature: Signature = key
        .sign_prehash(hash)
        .map_err(|_| Error::IdentitySignature)?;
    Ok(signature.to_bytes().into())
}

#[derive(Serialize, Deserialize)]
struct RegistrationWire {
    public_key: String,
    proof: String,
    signature: String,
}

impl From<&Registration> for RegistrationWire {
    fn from(item: &Registration) -> Self {
        Self {
            public_key: hex::encode(&item.public_key),
            proof: hex::encode(&item.proof),
            signature: hex::encode(item.signature),
        }
    }
}

impl TryFrom<RegistrationWire> for Registration {
    type Error = Box<dyn std::error::Error>;
    fn try_from(item: RegistrationWire) -> Result<Self> {
        Ok(Self {
            public_key: hex::decode(item.public_key)?,
            proof: hex::decode(item.proof)?,
            signature: fixed(&item.signature)?,
        })
    }
}

#[derive(Serialize, Deserialize)]
struct ShuffleWire {
    shuffler: u8,
    encrypted_deck: String,
    proof: String,
    signature: String,
}

impl From<&ShuffleStep> for ShuffleWire {
    fn from(item: &ShuffleStep) -> Self {
        Self {
            shuffler: item.shuffler,
            encrypted_deck: hex::encode(&item.encrypted_deck),
            proof: hex::encode(&item.proof),
            signature: hex::encode(item.signature),
        }
    }
}

impl TryFrom<ShuffleWire> for ShuffleStep {
    type Error = Box<dyn std::error::Error>;
    fn try_from(item: ShuffleWire) -> Result<Self> {
        Ok(Self {
            shuffler: item.shuffler,
            encrypted_deck: hex::decode(item.encrypted_deck)?,
            proof: hex::decode(item.proof)?,
            signature: fixed(&item.signature)?,
        })
    }
}

#[derive(Serialize, Deserialize)]
struct ShareWire {
    sender: u8,
    slot: u8,
    proof: String,
}

impl From<&Share> for ShareWire {
    fn from(item: &Share) -> Self {
        Self {
            sender: item.sender,
            slot: item.slot,
            proof: hex::encode([&item.token[..], &item.proof[..]].concat()),
        }
    }
}

impl TryFrom<ShareWire> for Share {
    type Error = Box<dyn std::error::Error>;
    fn try_from(item: ShareWire) -> Result<Self> {
        let proof: [u8; 131] = fixed(&item.proof)?;
        Ok(Self {
            sender: item.sender,
            slot: item.slot,
            token: proof[..33].to_vec(),
            proof: proof[33..].to_vec(),
        })
    }
}

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
enum Request {
    Identity,
    Sign {
        digest: String,
    },
    Register {
        roster: Vec<Participant>,
        fund: String,
        table: String,
        nonce: String,
    },
    Start {
        registrations: Vec<RegistrationWire>,
    },
    Propose,
    Apply {
        step: ShuffleWire,
    },
    Prepare,
    SendHole {
        outpoint: String,
        recipient: u8,
    },
    ReceiveHoles {
        outpoint: String,
        packets: Vec<ShareWire>,
    },
    OwnCards,
    ReleaseBoard {
        outpoint: String,
        street: u8,
        slots: Vec<u8>,
    },
    Showdown {
        outpoint: String,
    },
}

struct View(ProtectedState);
impl ActivationView for View {
    fn current_protected(&self) -> Option<ProtectedState> {
        Some(self.0)
    }
}

fn view(hand: &PreparedHand, outpoint: &str, phase: Phase) -> Result<View> {
    Ok(View(ProtectedState {
        binding: hand.activation_binding(),
        outpoint: fixed(outpoint)?,
        phase,
        fold_actor: None,
        exited_at: [None; SEATS],
    }))
}

// Match the pinned Ziffle canonical deck used by #404. These are public encodings.
fn card_table() -> Vec<String> {
    let mut rng = StdRng::from_seed(Sha256::digest(b"CARDS-V1").into());
    (0..poker_privacy::CARDS)
        .map(|_| {
            let point = Affine::from(Affine::generator() * Fr::rand(&mut rng));
            let mut bytes = Vec::new();
            point
                .serialize_compressed(&mut bytes)
                .expect("in-memory card encoding");
            hex::encode(bytes)
        })
        .collect()
}

struct Player {
    seat: u8,
    identity: SigningKey,
    terms: Option<poker_privacy::HandTerms>,
    local: Option<LocalKey>,
    transcript: Option<Transcript>,
    public_keys: Vec<String>,
    deck: Vec<u8>,
    hand: Option<PreparedHand>,
    owned: Vec<(u8, u8, Vec<HoleShare>)>,
}

impl Player {
    fn new(seat: u8) -> Self {
        Self {
            seat,
            identity: SigningKey::random(&mut OsRng),
            terms: None,
            local: None,
            transcript: None,
            public_keys: Vec::new(),
            deck: Vec::new(),
            hand: None,
            owned: Vec::new(),
        }
    }

    fn register(
        &mut self,
        roster: Vec<Participant>,
        fund: String,
        table: String,
        nonce: String,
    ) -> Result<Value> {
        if self.local.is_some() {
            return Err("seat already registered".into());
        }
        let identities = roster
            .iter()
            .map(|item| fixed::<33>(&item.identity_key))
            .collect::<Result<Vec<_>>>()?;
        let count = identities.len();
        if !(2..=SEATS).contains(&count) || usize::from(self.seat) >= count {
            return Err("seat or active table size is invalid".into());
        }
        if identities[usize::from(self.seat)]
            != self
                .identity
                .verifying_key()
                .to_encoded_point(true)
                .as_bytes()
        {
            return Err("own identity must occupy the invited seat".into());
        }
        let terms = Terms {
            button: 0,
            small_blind: 1_000,
            big_blind: 2_000,
            buy_ins: vec![10_000; count],
            bonds: vec![250_000; count],
            fee_reserves: vec![0; count],
        };
        let rules = Sha256::digest(serde_json::to_vec(&terms)?).into();
        let signed = SignedHand::open(HandTerms {
            profile: RULES_PROFILE.into(),
            network: Network::Regtest,
            table_id: table,
            hand_nonce: nonce,
            funding: FundingOutpoint {
                txid: fund,
                vout: 0,
            },
            proof_profile: poker_privacy::PROFILE.into(),
            settlement_policy: "funded-flop-fixture-v1".into(),
            roster,
            terms,
        })?;
        let hand_id = fixed(signed.hand_id())?;
        let network = Sha256::digest(b"poker-406-regtest-fixture").into();
        let privacy = poker_privacy::HandTerms::for_roster(
            network,
            hand_id,
            rules,
            &identities,
            &(1..count as u8)
                .chain(std::iter::once(0))
                .collect::<Vec<_>>(),
        )?;
        let (local, registration) = make_key(&privacy, self.seat, &mut OsRng, |hash| {
            ident_sign(&self.identity, hash)
        })?;
        self.terms = Some(privacy);
        self.local = Some(local);
        Ok(
            json!({"hand_id": signed.hand_id(), "registration": RegistrationWire::from(&registration)}),
        )
    }

    fn prepare(&mut self) -> Result<Value> {
        let hand = self
            .transcript
            .take()
            .ok_or("missing shuffle transcript")?
            .prepare()?;
        let statement = |slot: u8| {
            let start = usize::from(slot) * 66;
            json!({"slot": slot, "ciphertext": hex::encode(&self.deck[start..start + 66])})
        };
        let mut holes = Vec::new();
        for seat in 0..hand.player_count() as u8 {
            for slot in hand.hole_slots(seat)? {
                let mut item = statement(slot);
                item["seat"] = json!(seat);
                holes.push(item);
            }
        }
        let binding = hand.activation_binding();
        let flop = hand.player_count() as u8 * 2 + 1;
        let result = json!({"hand_id": hex::encode(binding.hand_id), "terms": hex::encode(binding.terms),
                            "deck": hex::encode(binding.deck), "public_keys": self.public_keys,
                            "card_encodings": card_table(), "statements": ([flop, flop + 1, flop + 2].map(statement)),
                            "turn_statement": statement(flop + 4), "river_statement": statement(flop + 6),
                            "hole_statements": holes});
        self.hand = Some(hand);
        Ok(result)
    }

    fn deal(&mut self, outpoint: &str, packets: Vec<ShareWire>) -> Result<Value> {
        if !self.owned.is_empty() {
            return Err("hole cards already dealt".into());
        }
        let hand = self.hand.as_ref().ok_or("deck not verified")?;
        let local = self.local.as_ref().ok_or("seat not registered")?;
        let view = view(hand, outpoint, Phase::PrivateDeal)?;
        let packets = packets
            .into_iter()
            .map(|packet| {
                Ok(HoleShare {
                    recipient: self.seat,
                    share: packet.try_into()?,
                })
            })
            .collect::<Result<Vec<_>>>()?;
        let slots = hand.hole_slots(self.seat)?;
        if packets.len() != 2 * (hand.player_count() - 1)
            || packets.iter().any(|p| !slots.contains(&p.share.slot))
        {
            return Err("expected one share from each other seat for each owned slot".into());
        }
        let mut owned = Vec::new();
        for slot in slots {
            let others: Vec<_> = packets
                .iter()
                .filter(|p| p.share.slot == slot)
                .cloned()
                .collect();
            let card = hand.open_owned_hole(local, slot, &others, &view, &mut OsRng)?;
            owned.push((slot, card, others));
        }
        self.owned = owned;
        Ok(
            json!({"verified_hole_cards": self.owned.len(), "received_private_shares": packets.len()}),
        )
    }

    fn run(&mut self, command: Request) -> Result<Value> {
        match command {
            Request::Identity => Ok(json!(hex::encode(
                self.identity.verifying_key().to_encoded_point(true)
            ))),
            Request::Sign { digest } => {
                let sig: Signature = self.identity.sign_prehash(&fixed::<32>(&digest)?)?;
                Ok(json!(hex::encode(sig.to_der().as_bytes())))
            }
            Request::Register {
                roster,
                fund,
                table,
                nonce,
            } => self.register(roster, fund, table, nonce),
            Request::Start { registrations } => {
                let registrations = registrations
                    .into_iter()
                    .map(Registration::try_from)
                    .collect::<Result<Vec<_>>>()?;
                let terms = self.terms.take().ok_or("seat not registered")?;
                self.transcript = Some(Transcript::for_roster(terms, &registrations)?);
                self.public_keys = registrations
                    .iter()
                    .map(|item| hex::encode(&item.public_key))
                    .collect();
                Ok(json!(registrations.len()))
            }
            Request::Propose => {
                let transcript = self.transcript.as_ref().ok_or("shuffle not initialized")?;
                let local = self.local.as_ref().ok_or("seat not registered")?;
                let step = transcript
                    .propose(local, &mut OsRng, |hash| ident_sign(&self.identity, hash))?;
                Ok(json!(ShuffleWire::from(&step)))
            }
            Request::Apply { step } => {
                let step = step.try_into()?;
                self.transcript
                    .as_mut()
                    .ok_or("shuffle not initialized")?
                    .apply(&step)?;
                self.deck = step.encrypted_deck;
                Ok(json!(step.shuffler))
            }
            Request::Prepare => self.prepare(),
            Request::SendHole {
                outpoint,
                recipient,
            } => {
                let hand = self.hand.as_ref().ok_or("deck not verified")?;
                let local = self.local.as_ref().ok_or("seat not registered")?;
                let view = view(hand, &outpoint, Phase::PrivateDeal)?;
                let slots = hand.hole_slots(recipient)?;
                let shares = slots
                    .into_iter()
                    .map(|slot| {
                        Ok(ShareWire::from(
                            &hand
                                .release_hole_share(local, recipient, slot, &view, &mut OsRng)?
                                .share,
                        ))
                    })
                    .collect::<Result<Vec<_>>>()?;
                Ok(json!(shares))
            }
            Request::ReceiveHoles { outpoint, packets } => self.deal(&outpoint, packets),
            Request::OwnCards => {
                if self.owned.len() != 2 {
                    return Err("hole cards were not dealt".into());
                }
                Ok(json!([self.owned[0].1, self.owned[1].1]))
            }
            Request::ReleaseBoard {
                outpoint,
                street,
                slots,
            } => {
                let street = match street {
                    1 => Street::Flop,
                    2 => Street::Turn,
                    3 => Street::River,
                    _ => return Err("invalid reveal street".into()),
                };
                let hand = self.hand.as_ref().ok_or("deck not verified")?;
                let local = self.local.as_ref().ok_or("seat not registered")?;
                let view = view(hand, &outpoint, Phase::BoardReveal(street))?;
                let shares = slots
                    .into_iter()
                    .map(|slot| {
                        Ok(ShareWire::from(&hand.release_board_share(
                            local, street, slot, &view, &mut OsRng,
                        )?))
                    })
                    .collect::<Result<Vec<_>>>()?;
                Ok(json!(shares))
            }
            Request::Showdown { outpoint } => {
                let hand = self.hand.as_ref().ok_or("deck not verified")?;
                let local = self.local.as_ref().ok_or("seat not registered")?;
                let view = view(hand, &outpoint, Phase::Showdown)?;
                if self.owned.len() != 2 {
                    return Err("hole cards were not dealt".into());
                }
                let mut openings = Vec::new();
                for (slot, dealt, others) in &self.owned {
                    let (card, own) =
                        hand.show_owned_hole(local, *slot, others, &view, &mut OsRng)?;
                    if card != *dealt {
                        return Err("showdown differs from the private deal".into());
                    }
                    openings.extend(others.iter().map(|item| ShareWire::from(&item.share)));
                    openings.push(ShareWire::from(&own));
                }
                Ok(json!(openings))
            }
        }
    }
}

fn main() -> Result<()> {
    let seat = std::env::args()
        .nth(1)
        .ok_or("usage: poker-peer-crypto SEAT")?
        .parse::<u8>()?;
    if usize::from(seat) >= SEATS {
        return Err("seat outside table".into());
    }
    let mut player = Player::new(seat);
    let mut out = io::stdout().lock();
    for line in io::stdin().lock().lines() {
        let response = match player.run(serde_json::from_str::<Request>(&line?)?) {
            Ok(value) => json!({"ok": value}),
            Err(error) => json!({"error": error.to_string()}),
        };
        writeln!(out, "{response}")?;
        out.flush()?;
    }
    Ok(())
}
