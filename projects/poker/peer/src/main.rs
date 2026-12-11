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
use serde::{Deserialize, Deserializer, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;

const TESTNET_GENESIS: &str = "000000000933ea01ad0ee984209779baaec3ced90fa3f408719526f8d77f4943";
const TESTNET_GENESIS_ACTIVATION_HEIGHT: u32 = 1_344_302;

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
#[serde(deny_unknown_fields)]
struct RegistrationNetwork {
    name: String,
    genesis: String,
    checkpoint: Checkpoint,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Checkpoint {
    height: u32,
    hash: String,
}

fn present_network<'de, D>(
    deserializer: D,
) -> std::result::Result<Option<RegistrationNetwork>, D::Error>
where
    D: Deserializer<'de>,
{
    RegistrationNetwork::deserialize(deserializer).map(Some)
}

fn nonzero_hash(wire: &str, label: &str) -> Result<Hash> {
    let invalid = || format!("{label} must be a nonzero lowercase 32-byte hash");
    let bytes = fixed(wire).map_err(|_| invalid())?;
    if bytes == [0; 32] || hex::encode(bytes) != wire {
        return Err(invalid().into());
    }
    Ok(bytes)
}

fn registration_domain(
    table: String,
    network: Option<RegistrationNetwork>,
) -> Result<(Network, String, Hash)> {
    let Some(network) = network else {
        return Ok((
            Network::Regtest,
            table,
            Sha256::digest(b"poker-406-regtest-fixture").into(),
        ));
    };
    if network.name != "bsv-testnet" || network.genesis != TESTNET_GENESIS {
        return Err("registration network must use the BSV Testnet genesis".into());
    }
    let genesis = fixed::<32>(&network.genesis)?;
    let checkpoint = nonzero_hash(&network.checkpoint.hash, "checkpoint hash")?;
    if network.checkpoint.height < TESTNET_GENESIS_ACTIVATION_HEIGHT || checkpoint == genesis {
        return Err(
            "Testnet registration requires a checkpoint at or after BSV Genesis activation".into(),
        );
    }
    let table = nonzero_hash(&table, "room table digest")?;

    // The caller authenticates the checkpoint. Commit its exact display-order
    // bytes and big-endian height without changing the shared rules ABI.
    let mut chain = Sha256::new();
    chain.update(b"poker-406-testnet-chain-v1\0");
    chain.update(genesis);
    chain.update(network.checkpoint.height.to_be_bytes());
    chain.update(checkpoint);
    let privacy_network: Hash = chain.finalize().into();

    // The existing signed table field also binds this chain and the room table.
    let mut signed_table = Sha256::new();
    signed_table.update(b"poker-406-testnet-table-v1\0");
    signed_table.update(privacy_network);
    signed_table.update(table);
    Ok((
        Network::Testnet,
        hex::encode(signed_table.finalize()),
        privacy_network,
    ))
}

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
enum Request {
    Capabilities,
    Identity,
    Sign {
        digest: String,
    },
    Register {
        roster: Vec<Participant>,
        fund: String,
        table: String,
        nonce: String,
        #[serde(default, deserialize_with = "present_network")]
        network: Option<RegistrationNetwork>,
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
        network: Option<RegistrationNetwork>,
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
        let (network, table_id, privacy_network) = registration_domain(table, network)?;
        let signed = SignedHand::open(HandTerms {
            profile: RULES_PROFILE.into(),
            network,
            table_id,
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
        let privacy = poker_privacy::HandTerms::for_roster(
            privacy_network,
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
            Request::Capabilities => Ok(json!({"testnet_registration": 1})),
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
                network,
            } => self.register(roster, fund, table, nonce, network),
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

#[cfg(test)]
mod tests {
    use super::*;

    const TESTNET_CHECKPOINT: &str =
        "00000000abababababababababababababababababababababababababababab";

    fn test_player(seat: u8) -> Player {
        let mut player = Player::new(seat);
        // Fixed keys only for synthetic local registration tests.
        player.identity = SigningKey::from_slice(&[seat + 1; 32]).unwrap();
        player
    }

    fn test_roster() -> Vec<Participant> {
        (0..2)
            .map(|seat| Participant {
                identity_key: hex::encode(
                    test_player(seat)
                        .identity
                        .verifying_key()
                        .to_encoded_point(true),
                ),
                payout_script: "51".into(),
            })
            .collect()
    }

    fn request(roster: &[Participant], network: Option<Value>) -> Value {
        let mut request = json!({"op": "register", "roster": roster, "fund": "42".repeat(32),
                                "table": "31".repeat(32), "nonce": "53".repeat(32)});
        if let Some(network) = network {
            request["network"] = network;
        }
        request
    }

    fn testnet() -> Value {
        json!({"name": "bsv-testnet", "genesis": TESTNET_GENESIS,
               "checkpoint": {"height": TESTNET_GENESIS_ACTIVATION_HEIGHT, "hash": TESTNET_CHECKPOINT}})
    }

    #[test]
    fn capabilities_advertise_testnet_registration_without_changing_identity() -> Result<()> {
        let mut player = test_player(0);
        let before = player.run(Request::Identity)?;
        let capability = player.run(serde_json::from_str(r#"{"op":"capabilities"}"#)?)?;
        assert_eq!(capability, json!({"testnet_registration": 1}));
        assert_eq!(player.run(Request::Identity)?, before);
        assert!(player.local.is_none());
        Ok(())
    }

    #[test]
    fn absent_network_keeps_original_hand_and_privacy_commitments() -> Result<()> {
        let roster = test_roster();
        let mut player = test_player(0);
        let registered = player.run(serde_json::from_value(request(&roster, None))?)?;
        let terms = Terms {
            button: 0,
            small_blind: 1_000,
            big_blind: 2_000,
            buy_ins: vec![10_000; 2],
            bonds: vec![250_000; 2],
            fee_reserves: vec![0; 2],
        };
        let rules = Sha256::digest(serde_json::to_vec(&terms)?).into();
        let original = SignedHand::open(HandTerms {
            profile: RULES_PROFILE.into(),
            network: Network::Regtest,
            table_id: "31".repeat(32),
            hand_nonce: "53".repeat(32),
            funding: FundingOutpoint {
                txid: "42".repeat(32),
                vout: 0,
            },
            proof_profile: poker_privacy::PROFILE.into(),
            settlement_policy: "funded-flop-fixture-v1".into(),
            roster: roster.clone(),
            terms,
        })?;
        let expected = poker_privacy::HandTerms::for_roster(
            Sha256::digest(b"poker-406-regtest-fixture").into(),
            fixed(original.hand_id())?,
            rules,
            &[
                fixed(&roster[0].identity_key)?,
                fixed(&roster[1].identity_key)?,
            ],
            &[1, 0],
        )?;
        assert_eq!(registered["hand_id"], original.hand_id());
        assert_eq!(player.terms.unwrap().commitment(), expected.commitment());
        Ok(())
    }

    #[test]
    fn testnet_table_context_pins_checkpoint_and_room() -> Result<()> {
        let room = "31".repeat(32);
        let (network, table, chain) =
            registration_domain(room.clone(), Some(serde_json::from_value(testnet())?))?;
        assert!(matches!(network, Network::Testnet));
        assert_eq!(
            hex::encode(chain),
            "0b3e67b5239113e5cbb67c03eae0b627991f93e807689675d41b3e17bb9c5b59"
        );
        assert_eq!(
            table,
            "cbe0edd748025a4e8e9029beebee3c74c544ca83fcd436e84b632d12df92439e"
        );
        for (field, replacement) in [
            ("height", json!(TESTNET_GENESIS_ACTIVATION_HEIGHT + 1)),
            ("hash", json!("c7".repeat(32))),
        ] {
            let mut different = testnet();
            different["checkpoint"][field] = replacement;
            let (_, other_table, other_chain) =
                registration_domain(room.clone(), Some(serde_json::from_value(different)?))?;
            assert_ne!(other_chain, chain);
            assert_ne!(other_table, table);
        }
        let (_, other_table, same_chain) =
            registration_domain("32".repeat(32), Some(serde_json::from_value(testnet())?))?;
        assert_eq!(same_chain, chain);
        assert_ne!(other_table, table);
        Ok(())
    }

    #[test]
    fn testnet_peers_verify_each_others_registrations_in_the_same_domain() -> Result<()> {
        let roster = test_roster();
        let command = request(&roster, Some(testnet()));
        let mut a = test_player(0);
        let mut b = test_player(1);
        let first = a.run(serde_json::from_value(command.clone())?)?;
        let second = b.run(serde_json::from_value(command)?)?;
        assert_eq!(first["hand_id"], second["hand_id"]);
        assert_eq!(
            a.terms.as_ref().unwrap().commitment(),
            b.terms.as_ref().unwrap().commitment()
        );
        let start = json!({"op": "start", "registrations": [first["registration"], second["registration"]]});
        let mut legacy = test_player(0);
        let legacy_registration = legacy.run(serde_json::from_value(request(&roster, None))?)?;
        assert_ne!(legacy_registration["hand_id"], first["hand_id"]);
        assert!(legacy.run(serde_json::from_value(start.clone())?).is_err());
        assert_eq!(a.run(serde_json::from_value(start.clone())?)?, json!(2));
        assert_eq!(b.run(serde_json::from_value(start)?)?, json!(2));
        Ok(())
    }

    #[test]
    fn malformed_network_and_placeholder_checkpoints_are_rejected() -> Result<()> {
        let roster = test_roster();
        for invalid in [
            Value::Null,
            json!({"name": "bsv-testnet"}),
            json!({
                "name": "bsv-testnet", "genesis": TESTNET_GENESIS,
                "checkpoint": {"height": TESTNET_GENESIS_ACTIVATION_HEIGHT, "hash": TESTNET_CHECKPOINT, "extra": true},
            }),
        ] {
            assert!(serde_json::from_value::<Request>(request(&roster, Some(invalid))).is_err());
        }

        let mut player = test_player(0);
        for (path, bad) in [
            ("/name", json!("bsv-mainnet")),
            ("/genesis", json!("91".repeat(32))),
            ("/checkpoint/height", json!(0)),
            (
                "/checkpoint/height",
                json!(TESTNET_GENESIS_ACTIVATION_HEIGHT - 1),
            ),
            ("/checkpoint/hash", json!("00".repeat(32))),
            ("/checkpoint/hash", json!(TESTNET_CHECKPOINT.to_uppercase())),
            ("/checkpoint/hash", json!(TESTNET_GENESIS)),
        ] {
            let mut invalid = testnet();
            *invalid.pointer_mut(path).unwrap() = bad;
            assert!(
                player
                    .run(serde_json::from_value(request(&roster, Some(invalid)))?)
                    .is_err()
            );
            assert!(player.local.is_none());
        }
        Ok(())
    }
}
