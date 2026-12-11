use k256::ecdsa::VerifyingKey;
use rand::{CryptoRng, RngCore};
use ziffle::{
    AggregatePublicKey, MaskedDeck, OwnershipProof, PublicKey, SecretKey, Shuffle, ShuffleProof,
    Verified,
};

use crate::{
    CARDS, Error, Hash, Identity, PreparedHand, SEATS, SignatureBytes, digest,
    wire::{check_point, decode, encode, encrypted_deck, identity_key, verify_signature},
};

const MAX_DECK: usize = CARDS * 66;
const MAX_SHUFFLE_PROOF: usize = 16_384;

pub struct HandTerms {
    pub(crate) commitment: Hash,
    pub(crate) hand_id: Hash,
    pub(crate) identities: Vec<VerifyingKey>,
    pub(crate) deal_order: Vec<u8>,
}

impl HandTerms {
    pub fn new(
        network: Hash,
        hand_id: Hash,
        rules: Hash,
        roster: [Identity; SEATS],
        deal_order: [u8; SEATS],
    ) -> Result<Self, Error> {
        Self::for_roster(network, hand_id, rules, &roster, &deal_order)
    }

    /// Roster order fixes shuffle turns. Deal order separately fixes hole slots.
    pub fn for_roster(
        network: Hash,
        hand_id: Hash,
        rules: Hash,
        roster: &[Identity],
        deal_order: &[u8],
    ) -> Result<Self, Error> {
        let count = roster.len();
        let mut ordered_seats = deal_order.to_vec();
        ordered_seats.sort_unstable();
        if !(2..=SEATS).contains(&count)
            || ordered_seats.into_iter().ne(0..count as u8)
            || roster
                .iter()
                .enumerate()
                .any(|(i, key)| roster[..i].contains(key))
        {
            return Err(Error::Terms);
        }
        let keys = roster
            .iter()
            .map(identity_key)
            .collect::<Result<Vec<_>, _>>()?;
        let roster_bytes = roster.as_flattened();
        Ok(Self {
            commitment: digest(
                b"terms",
                &[&network, &hand_id, &rules, roster_bytes, deal_order],
            ),
            hand_id,
            identities: keys,
            deal_order: deal_order.to_vec(),
        })
    }

    pub fn player_count(&self) -> usize {
        self.identities.len()
    }

    pub fn commitment(&self) -> Hash {
        self.commitment
    }

    fn key_context(&self, seat: u8) -> Hash {
        digest(b"key-proof", &[&self.commitment, &[seat]])
    }
}

/// Held by exactly one player. The secret has no public serialization API.
pub struct LocalKey {
    pub(crate) seat: u8,
    pub(crate) terms: Hash,
    pub(crate) secret: SecretKey,
    pub(crate) public: PublicKey,
}

#[derive(Clone, Debug)]
pub struct Registration {
    pub public_key: Vec<u8>,
    pub proof: Vec<u8>,
    pub signature: SignatureBytes,
}

pub fn make_key(
    terms: &HandTerms,
    seat: u8,
    rng: &mut (impl RngCore + CryptoRng),
    sign: impl FnOnce(&Hash) -> Result<SignatureBytes, Error>,
) -> Result<(LocalKey, Registration), Error> {
    terms.identities.get(usize::from(seat)).ok_or(Error::Seat)?;
    let (secret, public, proof) = Shuffle::<CARDS>::default().keygen(rng, &terms.key_context(seat));
    let public_key = encode(&public);
    check_point(&public_key)?;
    let proof = encode(&proof);
    let signature = sign(&key_message(terms, seat, &public_key, &proof))?;
    let local = LocalKey {
        seat,
        terms: terms.commitment,
        secret,
        public,
    };
    Ok((
        local,
        Registration {
            public_key,
            proof,
            signature,
        },
    ))
}

fn key_message(terms: &HandTerms, seat: u8, public_key: &[u8], proof: &[u8]) -> Hash {
    digest(
        b"key-registration",
        &[&terms.commitment, &[seat], public_key, proof],
    )
}

#[derive(Clone, Debug)]
pub struct ShuffleStep {
    pub shuffler: u8,
    pub encrypted_deck: Vec<u8>,
    pub proof: Vec<u8>,
    pub signature: SignatureBytes,
}

pub struct Transcript {
    pub(crate) terms: HandTerms,
    pub(crate) shuffle: Shuffle<CARDS>,
    pub(crate) keys: Vec<Verified<PublicKey>>,
    public_keys: Vec<Vec<u8>>,
    aggregate_key: AggregatePublicKey,
    roster_commitment: Hash,
    round: u8,
    verified: Option<Verified<MaskedDeck<CARDS>>>,
    deck_commitment: Hash,
    deck_wire: Vec<u8>,
}

impl Transcript {
    pub fn new(terms: HandTerms, registrations: &[Registration; SEATS]) -> Result<Self, Error> {
        Self::for_roster(terms, registrations)
    }

    /// Verify every active seat's authenticated registration before accepting any shuffle.
    pub fn for_roster(terms: HandTerms, registrations: &[Registration]) -> Result<Self, Error> {
        if registrations.len() != terms.player_count() {
            return Err(Error::Terms);
        }
        let mut keys = Vec::with_capacity(registrations.len());
        for (seat, registration) in registrations.iter().enumerate() {
            let public = &registration.public_key;
            check_point(public)?;
            if registrations[..seat]
                .iter()
                .any(|previous| previous.public_key == *public)
            {
                return Err(Error::Key);
            }
            let key: PublicKey = decode(public, 33)?;
            let proof: OwnershipProof = decode(&registration.proof, 65)?;
            let seat_byte = seat as u8;
            verify_signature(
                &terms.identities[seat],
                &key_message(&terms, seat_byte, public, &registration.proof),
                &registration.signature,
            )?;
            keys.push(
                proof
                    .verify(key, &terms.key_context(seat_byte))
                    .ok_or(Error::KeyProof)?,
            );
        }
        let aggregate_key = AggregatePublicKey::new(&keys);
        let aggregate_bytes = encode(&aggregate_key);
        check_point(&aggregate_bytes)?;
        let public_keys: Vec<_> = registrations
            .iter()
            .map(|item| item.public_key.clone())
            .collect();
        let key_bytes = public_keys.concat();
        let roster_commitment = digest(
            b"joint-key",
            &[&terms.commitment, &aggregate_bytes, &key_bytes],
        );
        Ok(Self {
            terms,
            shuffle: Shuffle::default(),
            keys,
            public_keys,
            aggregate_key,
            roster_commitment,
            round: 0,
            verified: None,
            deck_commitment: digest(b"canonical-deck", &[]),
            deck_wire: Vec::new(),
        })
    }

    pub fn propose(
        &self,
        local: &LocalKey,
        rng: &mut (impl RngCore + CryptoRng),
        sign: impl FnOnce(&Hash) -> Result<SignatureBytes, Error>,
    ) -> Result<ShuffleStep, Error> {
        self.check_local(local)?;
        if local.seat != self.round || usize::from(self.round) >= self.terms.player_count() {
            return Err(Error::ShuffleOrder);
        }
        let context = self.shuffle_context();
        let (deck, proof) = match &self.verified {
            None => self
                .shuffle
                .shuffle_initial_deck(rng, self.aggregate_key, &context),
            Some(previous) => {
                self.shuffle
                    .shuffle_deck(rng, self.aggregate_key, previous, &context)
            }
        };
        let encrypted_deck = encode(&deck);
        let proof = encode(&proof);
        let signature = sign(&shuffle_message(&context, &encrypted_deck, &proof))?;
        Ok(ShuffleStep {
            shuffler: self.round,
            encrypted_deck,
            proof,
            signature,
        })
    }

    /// Observe the same ordered proof chain on every peer.
    pub fn apply(&mut self, step: &ShuffleStep) -> Result<(), Error> {
        if step.shuffler != self.round || usize::from(self.round) >= self.terms.player_count() {
            return Err(Error::ShuffleOrder);
        }
        let _ = encrypted_deck(&step.encrypted_deck)?;
        let deck: MaskedDeck<CARDS> = decode(&step.encrypted_deck, MAX_DECK)?;
        let proof: ShuffleProof<CARDS> = decode(&step.proof, MAX_SHUFFLE_PROOF)?;
        let context = self.shuffle_context();
        verify_signature(
            &self.terms.identities[usize::from(self.round)],
            &shuffle_message(&context, &step.encrypted_deck, &step.proof),
            &step.signature,
        )?;
        let verified = match &self.verified {
            None => self
                .shuffle
                .verify_initial_shuffle(self.aggregate_key, deck, proof, &context),
            Some(previous) => {
                self.shuffle
                    .verify_shuffle(self.aggregate_key, previous, deck, proof, &context)
            }
        }
        .ok_or(Error::ShuffleProof)?;
        self.verified = Some(verified);
        self.deck_commitment = digest(b"encrypted-deck", &[&step.encrypted_deck]);
        self.deck_wire.clone_from(&step.encrypted_deck);
        self.round += 1;
        Ok(())
    }

    pub fn prepare(self) -> Result<PreparedHand, Error> {
        if usize::from(self.round) != self.terms.player_count() {
            return Err(Error::IncompleteShuffle);
        }
        let ciphertexts = encrypted_deck(&self.deck_wire)?;
        let deck = self.verified.ok_or(Error::IncompleteShuffle)?;
        let deck_commitment = self.deck_commitment;
        Ok(PreparedHand::new(self, deck, ciphertexts, deck_commitment))
    }

    pub(crate) fn check_local(&self, local: &LocalKey) -> Result<(), Error> {
        let key = self
            .public_keys
            .get(usize::from(local.seat))
            .ok_or(Error::Seat)?;
        if local.terms != self.terms.commitment || &encode(&local.public) != key {
            return Err(Error::Key);
        }
        Ok(())
    }

    fn shuffle_context(&self) -> Hash {
        digest(
            b"shuffle-proof",
            &[
                &self.roster_commitment,
                &[self.round],
                &self.deck_commitment,
            ],
        )
    }
}

fn shuffle_message(context: &Hash, deck: &[u8], proof: &[u8]) -> Hash {
    digest(b"shuffle-step", &[context, deck, proof])
}

#[cfg(test)]
mod tests {
    use k256::ecdsa::{Signature, SigningKey, signature::hazmat::PrehashSigner};
    use rand::{SeedableRng, rngs::StdRng};

    use super::*;

    #[test]
    fn active_roster_rejects_missing_duplicate_and_cross_size_records() {
        let signers: [SigningKey; 3] =
            std::array::from_fn(|seat| SigningKey::from_slice(&[seat as u8 + 10; 32]).unwrap());
        let roster: [Identity; 3] = std::array::from_fn(|seat| {
            signers[seat]
                .verifying_key()
                .to_encoded_point(true)
                .as_bytes()
                .try_into()
                .unwrap()
        });
        let terms = |count| {
            let order = (1..count as u8)
                .chain(std::iter::once(0))
                .collect::<Vec<_>>();
            HandTerms::for_roster([1; 32], [2; 32], [3; 32], &roster[..count], &order).unwrap()
        };
        let sign = |seat: usize, hash: &Hash| {
            let signature: Signature = signers[seat].sign_prehash(hash).unwrap();
            Ok(signature.to_bytes().into())
        };
        let mut rng = StdRng::from_seed([83; 32]);
        let mut local = |count| {
            let table = terms(count);
            (0..count)
                .map(|seat| {
                    make_key(&table, seat as u8, &mut rng, |hash| sign(seat, hash)).unwrap()
                })
                .unzip::<_, _, Vec<_>, Vec<_>>()
        };
        let (_two_keys, mut two) = local(2);
        let (three_keys, three) = local(3);
        assert_ne!(terms(2).commitment(), terms(3).commitment());
        assert_eq!(
            Transcript::for_roster(terms(2), &two[..1]).err(),
            Some(Error::Terms)
        );
        assert_eq!(
            Transcript::for_roster(terms(2), &three).err(),
            Some(Error::Terms)
        );
        assert_eq!(
            HandTerms::for_roster([1; 32], [2; 32], [3; 32], &[roster[0], roster[0]], &[1, 0])
                .err(),
            Some(Error::Terms)
        );
        assert_eq!(
            HandTerms::for_roster([1; 32], [2; 32], [3; 32], &roster[..2], &[0, 0]).err(),
            Some(Error::Terms)
        );
        assert_eq!(
            Transcript::for_roster(terms(2), &[two[0].clone(), two[0].clone()]).err(),
            Some(Error::Key)
        );
        let mut small = Transcript::for_roster(terms(2), &two).unwrap();
        two[0] = three[0].clone();
        assert_eq!(
            Transcript::for_roster(terms(2), &two).err(),
            Some(Error::IdentitySignature)
        );
        let bigger = Transcript::for_roster(terms(3), &three).unwrap();
        let step = bigger
            .propose(&three_keys[0], &mut rng, |hash| sign(0, hash))
            .unwrap();
        assert_eq!(small.apply(&step), Err(Error::IdentitySignature));
        assert_eq!(small.round, 0);
    }

    #[test]
    fn authenticated_proof_for_a_different_initial_deck_is_rejected() {
        let signers: [SigningKey; SEATS] =
            std::array::from_fn(|i| SigningKey::from_slice(&[i as u8 + 10; 32]).unwrap());
        let roster = std::array::from_fn(|i| {
            signers[i]
                .verifying_key()
                .to_encoded_point(true)
                .as_bytes()
                .try_into()
                .unwrap()
        });
        let terms = HandTerms::new([1; 32], [2; 32], [3; 32], roster, [0, 1, 2, 3, 4, 5]).unwrap();
        let sign = |seat: usize, digest: &Hash| {
            let signature: Signature = signers[seat].sign_prehash(digest).unwrap();
            Ok(signature.to_bytes().into())
        };
        let mut rng = StdRng::from_seed([91; 32]);
        let registrations = std::array::from_fn(|seat| {
            make_key(&terms, seat as u8, &mut rng, |hash| sign(seat, hash))
                .unwrap()
                .1
        });
        let mut wrong = registrations.clone();
        wrong[0].proof = wrong[1].proof.clone();
        wrong[0].signature = sign(
            0,
            &key_message(&terms, 0, &wrong[0].public_key, &wrong[0].proof),
        )
        .unwrap();
        assert_eq!(
            Transcript::new(
                HandTerms::new([1; 32], [2; 32], [3; 32], roster, [0, 1, 2, 3, 4, 5]).unwrap(),
                &wrong
            )
            .err(),
            Some(Error::KeyProof)
        );

        let mut transcript = Transcript::new(terms, &registrations).unwrap();
        let key = transcript.aggregate_key;
        let context = transcript.shuffle_context();
        let (alternate, initial_proof) = transcript
            .shuffle
            .shuffle_initial_deck(&mut rng, key, &context);
        let alternate = transcript
            .shuffle
            .verify_initial_shuffle(key, alternate, initial_proof, &context)
            .unwrap();
        let (deck, valid_for_alternate) = transcript
            .shuffle
            .shuffle_deck(&mut rng, key, &alternate, &context);
        assert!(
            transcript
                .shuffle
                .verify_shuffle(key, &alternate, deck, valid_for_alternate, &context)
                .is_some()
        );
        let encrypted_deck = encode(&deck);
        let proof = encode(&valid_for_alternate);
        let signature = sign(0, &shuffle_message(&context, &encrypted_deck, &proof)).unwrap();
        assert_eq!(
            transcript.apply(&ShuffleStep {
                shuffler: 0,
                encrypted_deck,
                proof,
                signature
            }),
            Err(Error::ShuffleProof)
        );
        assert_eq!(transcript.round, 0);
    }
}
