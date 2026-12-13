#![cfg(feature = "public-fixtures")]
//! Deterministic simulator for the public-card fixture profile. Fixture events
//! are assertions made by the test scenario, including proof and timeout facts.

mod cards;

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

const PROFILE: &str = "public-cards-v1";
const MAX_MONEY: u128 = 2_100_000_000_000_000;
pub const MAX_FIXTURE_BYTES: u64 = 1 << 20;

type Amount = u64;
type Seat = u8;
type Result<T> = std::result::Result<T, &'static str>;

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Fixture {
    pub profile: String,
    pub hand: String,
    pub terms: Terms,
    pub events: Vec<Event>,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Terms {
    pub button: Seat,
    pub small_blind: Amount,
    pub big_blind: Amount,
    pub buy_ins: Vec<Amount>,
    pub bonds: Vec<Amount>,
    pub fee_reserves: Vec<Amount>,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Event {
    pub seq: u32,
    pub seat: Option<Seat>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub previous: Option<String>,
    #[serde(rename = "move")]
    pub move_: Action,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(tag = "action", rename_all = "snake_case", deny_unknown_fields)]
pub enum Action {
    Check,
    Call,
    RaiseTo { total: Amount },
    AllIn,
    FoldAndRelease { slots: Vec<u8> },
    RevealBoard { cards: Vec<u8> },
    Show { cards: [u8; 2] },
    MuckAndRetire,
    Settle,
    Default,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Phase {
    Betting,
    Board,
    Showdown,
    Ready,
    Closed,
}

#[derive(Clone, Debug, Serialize)]
pub struct Player {
    pub balance: Amount,
    pub committed: Amount,
    pub vested: Amount,
    pub bond: Amount,
    pub fee_reserve: Amount,
    pub active: bool,
    street_put: Amount,
    seen_price: Option<Amount>,
    hand: Option<[u8; 2]>,
}

#[derive(Clone, Copy, Debug, Default, Serialize, PartialEq, Eq)]
pub struct Payment {
    pub balance: Amount,
    pub game: Amount,
    pub vested: Amount,
    pub bond: Amount,
    pub fee_reserve: Amount,
}

impl Payment {
    pub fn total(self) -> Amount {
        self.balance + self.game + self.vested + self.bond + self.fee_reserve
    }
}

#[derive(Clone, Debug, Serialize)]
struct Pot {
    value: Amount,
    eligible: Vec<Seat>,
}

#[derive(Clone, Debug, Serialize)]
pub struct State {
    pub seq: u32,
    pub phase: Phase,
    pub street: u8,
    pub seats: Vec<Player>,
    pub board: Vec<u8>,
    pub paid_total: Amount,
    actor: Option<Seat>,
    to_call: Amount,
    full_raise: Amount,
    last_aggressor: Option<Seat>,
    force_show: bool,
    released: Vec<Vec<u8>>,
    pots: Vec<Pot>,
}

#[derive(Debug, Serialize)]
pub struct DefaultAmounts {
    pub seat: Seat,
    pub w: Amount,
    pub deduction: Amount,
}

#[derive(Debug, Serialize)]
pub struct Step {
    pub previous: String,
    pub event_hex: String,
    pub state_hash: String,
    pub state: State,
    pub paid_now: Vec<Payment>,
    pub default: Option<DefaultAmounts>,
}

#[derive(Debug, Serialize)]
pub struct Replay {
    pub profile: &'static str,
    pub hand: String,
    pub initial_hash: String,
    pub initial: State,
    pub steps: Vec<Step>,
}

pub fn replay(input: &Fixture) -> std::result::Result<Replay, String> {
    if input.profile != PROFILE
        || input.hand.is_empty()
        || input.hand.len() > 64
        || !input
            .hand
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || b"._-".contains(&byte))
        || input.events.len() > 16_384
    {
        return Err("invalid fixture profile, hand identifier, or event count".into());
    }
    let terms = &input.terms;
    let mut state = State::open(terms)?;
    let total = state.escrow();
    let context = digest(
        b"mosaic-poker-fixture-context-v1",
        &(PROFILE, &input.hand, terms),
    );
    let initial_hash = digest(b"mosaic-poker-fixture-state-v1", &(&context, &state));
    let mut previous = initial_hash.clone();
    let mut steps = Vec::with_capacity(input.events.len());
    let initial = state.clone();
    for event in &input.events {
        if state.seq.checked_add(1) != Some(event.seq)
            || event
                .previous
                .as_ref()
                .is_some_and(|asserted| asserted != &previous)
        {
            return Err(format!(
                "event {}: stale, duplicate, or out-of-order event",
                event.seq
            ));
        }
        let mut paid_now = vec![Payment::default(); state.seats.len()];
        let default = state
            .apply(terms, event, &mut paid_now)
            .map_err(|error| format!("event {}: {error}", event.seq))?;
        state.seq = event.seq;
        state.paid_total += paid_now.iter().map(|pay| pay.total()).sum::<Amount>();
        if state.escrow() + state.paid_total != total {
            return Err(format!("event {}: money conservation failure", event.seq));
        }
        let canonical_event = (&context, &previous, event.seq, event.seat, &event.move_);
        let state_hash = digest(
            b"mosaic-poker-fixture-state-v1",
            &(&canonical_event, &state),
        );
        let event_bytes = serde_json::to_vec(&canonical_event).expect("bounded fixture encoding");
        steps.push(Step {
            previous,
            event_hex: hex(&event_bytes),
            state_hash: state_hash.clone(),
            state: state.clone(),
            paid_now,
            default,
        });
        previous = state_hash;
    }
    Ok(Replay {
        profile: PROFILE,
        hand: input.hand.clone(),
        initial_hash,
        initial,
        steps,
    })
}

fn digest(domain: &[u8], value: &impl Serialize) -> String {
    let mut state = Sha256::new();
    state.update(domain);
    state.update([0]);
    state.update(serde_json::to_vec(value).expect("bounded fixture encoding"));
    hex(&state.finalize())
}

fn hex(bytes: &[u8]) -> String {
    const ALPHABET: &[u8; 16] = b"0123456789abcdef";
    let mut output = String::with_capacity(bytes.len() * 2);
    for &byte in bytes {
        output.push(char::from(ALPHABET[usize::from(byte >> 4)]));
        output.push(char::from(ALPHABET[usize::from(byte & 15)]));
    }
    output
}

impl State {
    fn open(terms: &Terms) -> Result<Self> {
        let count = terms.buy_ins.len();
        if !(2..=9).contains(&count)
            || usize::from(terms.button) >= count
            || terms.bonds.len() != count
            || terms.fee_reserves.len() != count
            || terms.small_blind == 0
            || terms.big_blind < terms.small_blind
            || terms.buy_ins.contains(&0)
        {
            return Err("invalid table terms");
        }
        let chips: u128 = terms.buy_ins.iter().map(|&v| u128::from(v)).sum();
        let locked = chips
            + terms
                .bonds
                .iter()
                .chain(&terms.fee_reserves)
                .map(|&v| u128::from(v))
                .sum::<u128>();
        if locked > MAX_MONEY || u128::from(terms.big_blind) > MAX_MONEY {
            return Err("amount exceeds the BSV money bound");
        }
        for (&buy_in, &bond) in terms.buy_ins.iter().zip(&terms.bonds) {
            if u128::from(bond) < (count as u128 - 2) * chips + u128::from(buy_in) {
                return Err("insufficient entry bond");
            }
        }
        let mut state = Self {
            seq: 0,
            phase: Phase::Betting,
            street: 0,
            board: Vec::new(),
            paid_total: 0,
            seats: (0..count)
                .map(|i| Player {
                    balance: terms.buy_ins[i],
                    committed: 0,
                    vested: 0,
                    bond: terms.bonds[i],
                    fee_reserve: terms.fee_reserves[i],
                    active: true,
                    street_put: 0,
                    seen_price: None,
                    hand: None,
                })
                .collect(),
            actor: None,
            to_call: terms.big_blind,
            full_raise: terms.big_blind,
            last_aggressor: None,
            force_show: false,
            released: vec![Vec::new(); count],
            pots: Vec::new(),
        };
        let small = if count == 2 {
            terms.button
        } else {
            state.next(terms.button)
        };
        let big = state.next(small);
        state.post(small, terms.small_blind);
        state.post(big, terms.big_blind);
        state.continue_betting(terms, big)?;
        Ok(state)
    }

    pub fn obligor(&self) -> Option<Seat> {
        self.actor
    }

    pub fn unresolved_game(&self) -> Amount {
        self.seats
            .iter()
            .map(|p| p.committed + p.balance)
            .sum::<Amount>()
            + self.pots.iter().map(|pot| pot.value).sum::<Amount>()
    }

    pub fn escrow(&self) -> Amount {
        self.unresolved_game()
            + self
                .seats
                .iter()
                .map(|p| p.vested + p.bond + p.fee_reserve)
                .sum::<Amount>()
    }

    fn next(&self, seat: Seat) -> Seat {
        (seat + 1) % self.seats.len() as u8
    }

    fn clockwise(&self, after: Seat) -> impl Iterator<Item = Seat> + use<> {
        let count = self.seats.len() as u8;
        (1..=count).map(move |offset| (after + offset) % count)
    }

    fn active(&self) -> Vec<Seat> {
        self.seats
            .iter()
            .enumerate()
            .filter(|(_, player)| player.active)
            .map(|(seat, _)| seat as Seat)
            .collect()
    }

    fn betting_count(&self) -> usize {
        self.seats
            .iter()
            .filter(|p| p.active && p.balance > 0)
            .count()
    }

    fn post(&mut self, seat: Seat, maximum: Amount) {
        let player = &mut self.seats[usize::from(seat)];
        let paid = maximum.min(player.balance);
        player.balance -= paid;
        player.committed += paid;
        player.street_put += paid;
    }

    fn amount_due(&self, seat: Seat, betting_count: usize) -> Amount {
        let i = usize::from(seat);
        let price = if betting_count == 1 {
            self.seats
                .iter()
                .enumerate()
                .filter(|(other, _)| *other != i)
                .map(|(_, player)| player.street_put)
                .max()
                .unwrap_or(0)
        } else {
            self.to_call
        };
        price.saturating_sub(self.seats[i].street_put)
    }

    fn continue_betting(&mut self, terms: &Terms, after: Seat) -> Result<()> {
        let active = self.active();
        let betting = self.betting_count();
        self.actor = None;
        if active.len() > 1 {
            self.actor = self.clockwise(after).find(|&seat| {
                let p = &self.seats[usize::from(seat)];
                p.active
                    && p.balance > 0
                    && (self.amount_due(seat, betting) > 0
                        || (betting > 1 && p.seen_price.is_none()))
            });
            if self.actor.is_some() {
                return Ok(());
            }
        }
        self.return_uncalled()?;
        if active.len() == 1 {
            let winner = usize::from(active[0]);
            self.seats[winner].vested += self.seats.iter().map(|p| p.committed).sum::<Amount>();
            self.seats.iter_mut().for_each(|p| p.committed = 0);
            self.phase = Phase::Ready;
        } else if self.street < 3 {
            self.force_show |= betting <= 1;
            self.phase = Phase::Board;
            self.actor = self
                .clockwise(terms.button)
                .find(|seat| active.contains(seat));
        } else {
            self.force_show |= self.seats.iter().any(|p| p.active && p.balance == 0);
            self.start_showdown(terms)?;
        }
        Ok(())
    }

    fn return_uncalled(&mut self) -> Result<()> {
        let mut order: Vec<_> = (0..self.seats.len()).collect();
        order.sort_unstable_by_key(|&index| std::cmp::Reverse(self.seats[index].street_put));
        let excess = self.seats[order[0]].street_put - self.seats[order[1]].street_put;
        if excess > 0 {
            let player = &mut self.seats[order[0]];
            if !player.active {
                return Err("uncalled amount belongs to an already retired player");
            }
            player.committed -= excess;
            player.street_put -= excess;
            player.balance += excess;
        }
        Ok(())
    }

    fn apply(
        &mut self,
        terms: &Terms,
        event: &Event,
        paid: &mut [Payment],
    ) -> Result<Option<DefaultAmounts>> {
        if matches!(event.move_, Action::Settle) {
            if self.phase != Phase::Ready || event.seat.is_some() {
                return Err("settlement requires a ready hand and no player authority");
            }
            self.finish(paid);
            return Ok(None);
        }
        let seat = event
            .seat
            .filter(|value| Some(*value) == self.actor)
            .ok_or("wrong or absent obligor")?;
        let index = usize::from(seat);
        match (&event.move_, self.phase) {
            (Action::Default, Phase::Betting | Phase::Board | Phase::Showdown) => {
                return self.default(seat, paid).map(Some);
            }
            (Action::RevealBoard { cards }, Phase::Board) => self.reveal(terms, cards)?,
            (Action::Show { cards }, Phase::Showdown) => {
                self.check_cards(cards)?;
                self.seats[index].hand = Some(*cards);
                self.continue_showdown(terms, seat)?;
            }
            (Action::MuckAndRetire, Phase::Showdown) => {
                if self.force_show
                    || self
                        .pots
                        .iter()
                        .any(|pot| pot.eligible.as_slice() == [seat])
                {
                    return Err("show is mandatory");
                }
                self.retire(seat, &[], paid);
                self.continue_showdown(terms, seat)?;
            }
            (action, Phase::Betting) => {
                let betting = self.betting_count();
                let due = self.amount_due(seat, betting);
                match action {
                    Action::Check if due == 0 => {}
                    Action::Call if due > 0 => self.post(seat, due),
                    Action::RaiseTo { total } => self.increase(seat, *total, betting)?,
                    Action::AllIn if self.seats[index].balance <= due => self.post(seat, due),
                    Action::AllIn => {
                        let total = self.seats[index].street_put + self.seats[index].balance;
                        self.increase(seat, total, betting)?;
                    }
                    Action::FoldAndRelease { slots } => {
                        let first = 2 * self.seats.len() as u8 + 1;
                        let board_slots = [first, first + 1, first + 2, first + 4, first + 6];
                        if slots.as_slice() != &board_slots[self.board.len()..] {
                            return Err(
                                "exit bundle must contain exactly the unopened public slots",
                            );
                        }
                        self.retire(seat, slots, paid);
                    }
                    _ => return Err("illegal betting action"),
                }
                self.seats[index].seen_price = Some(self.to_call);
                self.continue_betting(terms, seat)?;
            }
            _ => return Err("action is illegal in this phase"),
        }
        Ok(None)
    }

    fn increase(&mut self, seat: Seat, total: Amount, betting: usize) -> Result<()> {
        let player = &self.seats[usize::from(seat)];
        let cap = player.street_put + player.balance;
        let increment = total.saturating_sub(self.to_call);
        let min_total = self.to_call + self.full_raise;
        if betting < 2
            || increment == 0
            || total > cap
            || (total < min_total && total != cap)
            || player
                .seen_price
                .is_some_and(|price| self.to_call.saturating_sub(price) < self.full_raise)
        {
            return Err("invalid or unreopened raise");
        }
        let put = total - player.street_put;
        if total >= min_total {
            self.full_raise = increment;
        }
        self.post(seat, put);
        self.to_call = total;
        self.last_aggressor = Some(seat);
        Ok(())
    }

    fn retire(&mut self, seat: Seat, slots: &[u8], paid: &mut [Payment]) {
        let i = usize::from(seat);
        let player = &mut self.seats[i];
        player.active = false;
        self.released[i].extend_from_slice(slots);
        paid[i].balance = std::mem::take(&mut player.balance);
        paid[i].bond = std::mem::take(&mut player.bond);
        for pot in &mut self.pots {
            pot.eligible.retain(|&eligible| eligible != seat);
        }
    }

    fn check_cards(&self, added: &[u8]) -> Result<()> {
        let mut seen = [false; 52];
        for &card in self
            .board
            .iter()
            .chain(self.seats.iter().filter_map(|p| p.hand.as_ref()).flatten())
            .chain(added)
        {
            let found = seen.get_mut(usize::from(card)).ok_or("invalid card")?;
            if std::mem::replace(found, true) {
                return Err("duplicate public card");
            }
        }
        Ok(())
    }

    fn reveal(&mut self, terms: &Terms, cards: &[u8]) -> Result<()> {
        if cards.len() != if self.street == 0 { 3 } else { 1 } {
            return Err("invalid board cardinality");
        }
        self.check_cards(cards)?;
        self.board.extend_from_slice(cards);
        self.street += 1;
        self.phase = Phase::Betting;
        self.to_call = 0;
        self.full_raise = terms.big_blind;
        self.last_aggressor = None;
        for p in &mut self.seats {
            p.street_put = 0;
            p.seen_price = None;
        }
        self.continue_betting(terms, terms.button)
    }

    fn start_showdown(&mut self, terms: &Terms) -> Result<()> {
        let mut caps: Vec<_> = self
            .seats
            .iter()
            .map(|p| p.committed)
            .filter(|&v| v > 0)
            .collect();
        caps.sort_unstable();
        caps.dedup();
        let mut floor = 0;
        for cap in caps {
            let value: Amount = self
                .seats
                .iter()
                .map(|p| p.committed.min(cap).saturating_sub(floor))
                .sum();
            let eligible = self
                .clockwise(terms.button)
                .filter(|&seat| {
                    let p = &self.seats[usize::from(seat)];
                    p.active && p.committed >= cap
                })
                .collect::<Vec<_>>();
            if eligible.is_empty() {
                return Err("contribution tier has no eligible seat");
            }
            self.pots.push(Pot { value, eligible });
            floor = cap;
        }
        self.seats.iter_mut().for_each(|p| p.committed = 0);
        self.phase = Phase::Showdown;
        let after = self
            .last_aggressor
            .filter(|&seat| self.seats[usize::from(seat)].active)
            .map_or(terms.button, |seat| {
                (seat + self.seats.len() as u8 - 1) % self.seats.len() as u8
            });
        self.continue_showdown(terms, after)
    }

    fn continue_showdown(&mut self, terms: &Terms, after: Seat) -> Result<()> {
        let mut remaining = Vec::new();
        for pot in std::mem::take(&mut self.pots) {
            if pot.eligible.len() == 1 {
                self.seats[usize::from(pot.eligible[0])].vested += pot.value;
            } else {
                remaining.push(pot);
            }
        }
        self.pots = remaining;
        self.actor = self.clockwise(after).find(|&seat| {
            let player = &self.seats[usize::from(seat)];
            player.active
                && player.hand.is_none()
                && (self.force_show || self.pots.iter().any(|pot| pot.eligible.contains(&seat)))
        });
        if self.actor.is_some() {
            return Ok(());
        }
        for pot in std::mem::take(&mut self.pots) {
            let mut ranked = Vec::new();
            for &seat in &pot.eligible {
                let hand = self.seats[usize::from(seat)]
                    .hand
                    .ok_or("missing showdown hand")?;
                ranked.push((seat, cards::rank_seven(&self.board, hand)));
            }
            let best = ranked
                .iter()
                .map(|(_, rank)| *rank)
                .max()
                .ok_or("pot has no eligible hand")?;
            let winners = self
                .clockwise(terms.button)
                .filter(|&seat| ranked.contains(&(seat, best)))
                .collect::<Vec<_>>();
            let count = winners.len() as Amount;
            for (index, winner) in winners.into_iter().enumerate() {
                self.seats[usize::from(winner)].vested +=
                    pot.value / count + Amount::from((index as Amount) < pot.value % count);
            }
        }
        self.phase = Phase::Ready;
        Ok(())
    }

    fn default(&mut self, seat: Seat, paid: &mut [Payment]) -> Result<DefaultAmounts> {
        let seats = self.active();
        if seats.len() < 2 || !seats.contains(&seat) {
            return Err("default requires at least two eligible players and a live obligor");
        }
        let w = self.unresolved_game();
        let index = usize::from(seat);
        let deduction =
            (seats.len() as u128 - 2) * u128::from(w) + u128::from(self.seats[index].balance);
        if deduction > u128::from(self.seats[index].bond) {
            return Err("live bond cannot cover exact default deduction");
        }
        for other in seats {
            if other != seat {
                paid[usize::from(other)].game = w;
                self.seats[usize::from(other)].balance = 0;
            }
        }
        self.seats[index].bond -= deduction as Amount;
        self.finish(paid);
        Ok(DefaultAmounts {
            seat,
            w,
            deduction: deduction as Amount,
        })
    }

    fn finish(&mut self, paid: &mut [Payment]) {
        for (player, payment) in self.seats.iter_mut().zip(paid) {
            payment.balance += std::mem::take(&mut player.balance);
            payment.vested += std::mem::take(&mut player.vested);
            payment.bond += std::mem::take(&mut player.bond);
            payment.fee_reserve += std::mem::take(&mut player.fee_reserve);
            player.committed = 0;
            player.active = false;
        }
        self.pots.clear();
        self.actor = None;
        self.phase = Phase::Closed;
    }
}
