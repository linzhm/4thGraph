use rand::{CryptoRng, RngCore};
use ziffle::{AggregateRevealToken, MaskedDeck, RevealToken, RevealTokenProof, Verified};

use crate::{
    CARDS, Error, Hash, LocalKey, SEATS, Transcript, digest,
    wire::{Ciphertext, check_point, decode, encode},
};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Street {
    Preflop,
    Flop,
    Turn,
    River,
}

impl Street {
    fn code(self) -> u8 {
        match self {
            Self::Preflop => 0,
            Self::Flop => 1,
            Self::Turn => 2,
            Self::River => 3,
        }
    }

    fn board_slots(self) -> &'static [u8] {
        match self {
            Self::Preflop => &[],
            Self::Flop => &[13, 14, 15],
            Self::Turn => &[17],
            Self::River => &[19],
        }
    }

    fn exit_slots(self) -> &'static [u8] {
        match self {
            Self::Preflop => &[13, 14, 15, 17, 19],
            Self::Flop => &[17, 19],
            Self::Turn => &[19],
            Self::River => &[],
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Phase {
    PrivateDeal,
    Betting(Street),
    BoardReveal(Street),
    Showdown,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ActivationBinding {
    pub hand_id: Hash,
    pub terms: Hash,
    pub deck: Hash,
}

/// Snapshot supplied by the caller's verified activation/current-state observer.
/// The funding contract and chain observer's verification belong to #405.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ProtectedState {
    pub binding: ActivationBinding,
    pub outpoint: [u8; 36],
    pub phase: Phase,
    pub fold_actor: Option<u8>,
    pub exited_at: [Option<Street>; SEATS],
}

/// Return only the currently protected state. Pending, reorged, spent, and
/// uncertain observations must return `None`. Every release consults this view.
pub trait ActivationView {
    fn current_protected(&self) -> Option<ProtectedState>;
}

#[derive(Clone, PartialEq, Eq)]
pub struct Share {
    pub sender: u8,
    pub slot: u8,
    pub token: Vec<u8>,
    pub proof: Vec<u8>,
}

impl core::fmt::Debug for Share {
    fn fmt(&self, formatter: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        formatter
            .debug_struct("Share")
            .field("sender", &self.sender)
            .field("slot", &self.slot)
            .finish_non_exhaustive()
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HoleShare {
    /// The transport delivers this share only to the named owner.
    pub recipient: u8,
    pub share: Share,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ExitBundle {
    pub sender: u8,
    pub street: Street,
    pub shares: Vec<Share>,
}

#[derive(Default)]
pub struct BoardShares {
    pub broadcast: Vec<Share>,
    pub exits: Vec<ExitBundle>,
}

#[derive(Clone, Copy)]
enum Purpose {
    Hole(u8),
    Board(Street),
    Exit(Street),
    Showdown(u8, [u8; 36]),
}

impl Purpose {
    fn bytes(self) -> [u8; 2] {
        match self {
            Self::Hole(recipient) => [0, recipient],
            Self::Board(street) => [1, street.code()],
            Self::Exit(street) => [2, street.code()],
            Self::Showdown(owner, _) => [3, owner],
        }
    }
}

type Token = Verified<RevealToken>;

pub struct PreparedHand {
    transcript: Transcript,
    deck: Verified<MaskedDeck<CARDS>>,
    ciphertexts: [Ciphertext; CARDS],
    binding: ActivationBinding,
}

impl PreparedHand {
    pub(crate) fn new(
        transcript: Transcript,
        deck: Verified<MaskedDeck<CARDS>>,
        ciphertexts: [Ciphertext; CARDS],
        deck_commitment: Hash,
    ) -> Self {
        let binding = ActivationBinding {
            hand_id: transcript.terms.hand_id,
            terms: transcript.terms.commitment,
            deck: deck_commitment,
        };
        Self {
            transcript,
            deck,
            ciphertexts,
            binding,
        }
    }

    pub fn activation_binding(&self) -> ActivationBinding {
        self.binding
    }

    pub fn hole_slots(&self, seat: u8) -> Result<[u8; 2], Error> {
        let deal_index = self
            .transcript
            .terms
            .deal_order
            .iter()
            .position(|&entry| entry == seat)
            .ok_or(Error::Seat)? as u8;
        Ok([deal_index, deal_index + SEATS as u8])
    }

    pub fn release_hole_share(
        &self,
        local: &LocalKey,
        recipient: u8,
        slot: u8,
        view: &impl ActivationView,
        rng: &mut (impl RngCore + CryptoRng),
    ) -> Result<HoleShare, Error> {
        if self.protected(view)?.phase != Phase::PrivateDeal
            || recipient == local.seat
            || !self.hole_slots(recipient)?.contains(&slot)
        {
            return Err(Error::Release);
        }
        let share = self.make_share(local, slot, Purpose::Hole(recipient), rng)?;
        Ok(HoleShare { recipient, share })
    }

    /// The owner's sixth token stays inside this call.
    pub fn open_owned_hole(
        &self,
        owner: &LocalKey,
        slot: u8,
        others: &[HoleShare],
        view: &impl ActivationView,
        rng: &mut (impl RngCore + CryptoRng),
    ) -> Result<u8, Error> {
        if self.protected(view)?.phase != Phase::PrivateDeal
            || !self.hole_slots(owner.seat)?.contains(&slot)
        {
            return Err(Error::Release);
        }
        if others.len() != SEATS - 1 {
            return Err(Error::ShareSet);
        }
        let purpose = Purpose::Hole(owner.seat);
        let mut tokens = [None; SEATS];
        for packet in others {
            if packet.recipient != owner.seat || packet.share.sender == owner.seat {
                return Err(Error::ShareSet);
            }
            self.insert_token(&mut tokens, &packet.share, slot, purpose)?;
        }
        let own = self.make_share(owner, slot, purpose, rng)?;
        self.insert_token(&mut tokens, &own, slot, purpose)?;
        self.open_card(slot, tokens)
    }

    /// A public showdown share uses a separate transcript from private dealing.
    pub fn release_showdown_share(
        &self,
        local: &LocalKey,
        owner: u8,
        slot: u8,
        view: &impl ActivationView,
        rng: &mut (impl RngCore + CryptoRng),
    ) -> Result<Share, Error> {
        let state = self.protected(view)?;
        if state.phase != Phase::Showdown
            || state.exited_at.get(usize::from(owner)) != Some(&None)
            || !self.hole_slots(owner)?.contains(&slot)
        {
            return Err(Error::Release);
        }
        self.make_share(local, slot, Purpose::Showdown(owner, state.outpoint), rng)
    }

    pub fn open_showdown_hole(
        &self,
        owner: u8,
        slot: u8,
        shares: &[Share],
        view: &impl ActivationView,
    ) -> Result<u8, Error> {
        let state = self.protected(view)?;
        if state.phase != Phase::Showdown
            || state.exited_at.get(usize::from(owner)) != Some(&None)
            || !self.hole_slots(owner)?.contains(&slot)
        {
            return Err(Error::Release);
        }
        if shares.len() != SEATS {
            return Err(Error::ShareSet);
        }
        let mut tokens = [None; SEATS];
        let purpose = Purpose::Showdown(owner, state.outpoint);
        for share in shares {
            self.insert_token(&mut tokens, share, slot, purpose)?;
        }
        self.open_card(slot, tokens)
    }

    pub fn release_board_share(
        &self,
        local: &LocalKey,
        street: Street,
        slot: u8,
        view: &impl ActivationView,
        rng: &mut (impl RngCore + CryptoRng),
    ) -> Result<Share, Error> {
        self.transcript.check_local(local)?;
        let state = self.protected(view)?;
        if state.phase != Phase::BoardReveal(street)
            || state.exited_at[usize::from(local.seat)].is_some()
            || !street.board_slots().contains(&slot)
        {
            return Err(Error::Release);
        }
        self.make_share(local, slot, Purpose::Board(street), rng)
    }

    /// Build exactly the authorized future board shares for an atomic fold.
    pub fn prepare_exit(
        &self,
        local: &LocalKey,
        street: Street,
        view: &impl ActivationView,
        rng: &mut (impl RngCore + CryptoRng),
    ) -> Result<ExitBundle, Error> {
        self.transcript.check_local(local)?;
        let state = self.protected(view)?;
        if state.phase != Phase::Betting(street)
            || state.fold_actor != Some(local.seat)
            || state.exited_at[usize::from(local.seat)].is_some()
        {
            return Err(Error::Release);
        }
        let shares = street
            .exit_slots()
            .iter()
            .map(|&slot| self.make_share(local, slot, Purpose::Exit(street), rng))
            .collect::<Result<_, _>>()?;
        Ok(ExitBundle {
            sender: local.seat,
            street,
            shares,
        })
    }

    pub fn verify_exit(
        &self,
        packet: &ExitBundle,
        view: &impl ActivationView,
    ) -> Result<(), Error> {
        let state = self.protected(view)?;
        if state.phase != Phase::Betting(packet.street)
            || state.fold_actor != Some(packet.sender)
            || state
                .exited_at
                .get(usize::from(packet.sender))
                .ok_or(Error::Seat)?
                .is_some()
        {
            return Err(Error::Release);
        }
        self.check_exit(packet)
    }

    pub fn open_board(
        &self,
        street: Street,
        slot: u8,
        packets: &BoardShares,
        view: &impl ActivationView,
    ) -> Result<u8, Error> {
        let state = self.protected(view)?;
        if state.phase != Phase::BoardReveal(street) || !street.board_slots().contains(&slot) {
            return Err(Error::Release);
        }
        if packets.broadcast.len() + packets.exits.len() != SEATS {
            return Err(Error::ShareSet);
        }
        let mut tokens = [None; SEATS];
        for share in &packets.broadcast {
            if state
                .exited_at
                .get(usize::from(share.sender))
                .ok_or(Error::Seat)?
                .is_some()
            {
                return Err(Error::ShareSet);
            }
            self.insert_token(&mut tokens, share, slot, Purpose::Board(street))?;
        }
        for packet in &packets.exits {
            if state.exited_at.get(usize::from(packet.sender)) != Some(&Some(packet.street)) {
                return Err(Error::ShareSet);
            }
            self.check_exit(packet)?;
            let share = packet
                .shares
                .iter()
                .find(|share| share.slot == slot)
                .ok_or(Error::ShareSet)?;
            self.insert_token(&mut tokens, share, slot, Purpose::Exit(packet.street))?;
        }
        self.open_card(slot, tokens)
    }

    fn check_exit(&self, packet: &ExitBundle) -> Result<(), Error> {
        let slots = packet.street.exit_slots();
        if packet.shares.len() != slots.len() || usize::from(packet.sender) >= SEATS {
            return Err(Error::ShareSet);
        }
        for (share, &slot) in packet.shares.iter().zip(slots) {
            if share.sender != packet.sender || share.slot != slot {
                return Err(Error::ShareSet);
            }
            self.verify_share(share, Purpose::Exit(packet.street))?;
        }
        Ok(())
    }

    fn protected(&self, view: &impl ActivationView) -> Result<ProtectedState, Error> {
        let state = view.current_protected().ok_or(Error::Activation)?;
        if state.binding != self.binding || state.outpoint[..32] == [0; 32] {
            return Err(Error::Activation);
        }
        Ok(state)
    }

    fn make_share(
        &self,
        local: &LocalKey,
        slot: u8,
        purpose: Purpose,
        rng: &mut (impl RngCore + CryptoRng),
    ) -> Result<Share, Error> {
        self.transcript.check_local(local)?;
        let card = self.deck.get(usize::from(slot)).ok_or(Error::Card)?;
        let context = self.share_context(local.seat, slot, purpose)?;
        let (token, proof) = card.reveal_token(rng, &local.secret, local.public, &context);
        Ok(Share {
            sender: local.seat,
            slot,
            token: encode(&token),
            proof: encode(&proof),
        })
    }

    fn verify_share(&self, share: &Share, purpose: Purpose) -> Result<Token, Error> {
        let key = self
            .transcript
            .keys
            .get(usize::from(share.sender))
            .ok_or(Error::Seat)?;
        let card = self.deck.get(usize::from(share.slot)).ok_or(Error::Card)?;
        check_point(&share.token)?;
        let token: RevealToken = decode(&share.token, 33)?;
        let proof: RevealTokenProof = decode(&share.proof, 98)?;
        let context = self.share_context(share.sender, share.slot, purpose)?;
        proof
            .verify(*key, token, card, &context)
            .ok_or(Error::ShareProof)
    }

    fn share_context(&self, sender: u8, slot: u8, purpose: Purpose) -> Result<Hash, Error> {
        let ciphertext = self.ciphertexts.get(usize::from(slot)).ok_or(Error::Card)?;
        let subject = [sender, slot];
        let purpose_bytes = purpose.bytes();
        let encoded = encode(ciphertext);
        let fields: [&[u8]; 5] = [
            &self.binding.terms,
            &self.binding.deck,
            &subject,
            &purpose_bytes,
            &encoded,
        ];
        if let Purpose::Showdown(_, outpoint) = purpose {
            return Ok(digest(
                b"showdown-share",
                &[
                    fields[0],
                    fields[1],
                    &subject,
                    &purpose_bytes,
                    &encoded,
                    &outpoint,
                ],
            ));
        }
        Ok(digest(b"decryption-share", &fields))
    }

    fn insert_token(
        &self,
        used: &mut [Option<Token>; SEATS],
        share: &Share,
        slot: u8,
        purpose: Purpose,
    ) -> Result<(), Error> {
        let target = used.get_mut(usize::from(share.sender)).ok_or(Error::Seat)?;
        if target.is_some() || share.slot != slot {
            return Err(Error::ShareSet);
        }
        *target = Some(self.verify_share(share, purpose)?);
        Ok(())
    }

    fn open_card(&self, slot: u8, tokens: [Option<Token>; SEATS]) -> Result<u8, Error> {
        let tokens = tokens
            .into_iter()
            .collect::<Option<Vec<_>>>()
            .ok_or(Error::ShareSet)?;
        let card = self.deck.get(usize::from(slot)).ok_or(Error::Card)?;
        self.transcript
            .shuffle
            .reveal_card(AggregateRevealToken::new(&tokens), card)
            .map(|index| index as u8)
            .ok_or(Error::Card)
    }
}
