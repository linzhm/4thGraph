use k256::ecdsa::{Signature, SigningKey, signature::Signer};
use mosaic_poker_rules::{
    Action, ActionEnvelope, EvidenceRequest, EvidenceVerifier, FundingOutpoint, HandTerms, Network,
    Participant, Phase, RULES_PROFILE, RejectExternalEvidence, Replay, SignedHand, SignedReplay,
    Step, Terms, replay,
};
use serde::Deserialize;
use sha2::{Digest, Sha256};

const E01: &str = include_str!("../../versions/reference-h1/core/fixtures/e01.json");
const E02: &str = include_str!("../../versions/reference-h1/core/fixtures/e02.json");
const SIDE_POTS: &str = include_str!("../../versions/reference-h1/core/fixtures/side-pots.json");
const VESTED_DEFAULT: &str =
    include_str!("../../versions/reference-h1/core/fixtures/vested-default.json");
const MUCK: &str = include_str!("../../versions/reference-h1/core/fixtures/muck-odd-chip.json");

#[derive(Deserialize)]
struct Scenario {
    hand: String,
    terms: Terms,
    events: Vec<ScenarioEvent>,
}

#[derive(Deserialize)]
struct ScenarioEvent {
    seq: u32,
    seat: Option<u8>,
    #[serde(rename = "move")]
    move_: Action,
}

fn scenario(json: &str) -> Scenario {
    serde_json::from_str(json).unwrap()
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn keys(count: usize) -> Vec<SigningKey> {
    // Published, deterministic fixture keys. Never use them for funds or private play.
    (1..=count)
        .map(|seat| {
            let mut bytes = [0; 32];
            bytes[31] = seat as u8;
            SigningKey::from_slice(&bytes).unwrap()
        })
        .collect()
}

fn hand_terms(name: &str, terms: Terms, keys: &[SigningKey]) -> HandTerms {
    HandTerms {
        profile: RULES_PROFILE.to_owned(),
        network: Network::Testnet,
        table_id: "11".repeat(32),
        hand_nonce: hex(&Sha256::digest(name.as_bytes())),
        funding: FundingOutpoint {
            txid: "22".repeat(32),
            vout: 0,
        },
        proof_profile: "test-public-card-assertions".into(),
        settlement_policy: "test-timeout-assertions".into(),
        roster: keys
            .iter()
            .map(|key| Participant {
                identity_key: hex(key.verifying_key().to_encoded_point(true).as_bytes()),
                payout_script: format!(
                    "21{}ac",
                    hex(key.verifying_key().to_encoded_point(true).as_bytes())
                ),
            })
            .collect(),
        terms,
    }
}

fn sign(action: &mut ActionEnvelope, key: &SigningKey) {
    let signature: Signature = key.sign(&action.signing_bytes());
    action.signature = Some(hex(signature.to_bytes().as_ref()));
}

fn fixture_claim(action: &ActionEnvelope) -> [u8; 32] {
    let mut unsigned = action.clone();
    unsigned.evidence_id = None;
    Sha256::digest(unsigned.signing_bytes()).into()
}

struct PublicFixtureEvidence;

impl EvidenceVerifier for PublicFixtureEvidence {
    fn verify(&self, request: EvidenceRequest<'_>) -> Result<(), String> {
        if request.terms.proof_profile != "test-public-card-assertions"
            || request.terms.settlement_policy != "test-timeout-assertions"
            || request.state.obligor() != request.action.seat
            || request.evidence_id != fixture_claim(request.action)
        {
            return Err("fixture assertion is not bound to this action".into());
        }
        Ok(())
    }
}

fn prepared(
    hand: &SignedHand,
    seat: Option<u8>,
    move_: Action,
    keys: &[SigningKey],
) -> ActionEnvelope {
    let mut action = hand.next_action(seat, move_, None).unwrap();
    if matches!(
        action.move_,
        Action::Default | Action::RevealBoard { .. } | Action::Show { .. }
    ) || matches!(&action.move_, Action::FoldAndRelease { slots } if !slots.is_empty())
    {
        action.evidence_id = Some(hex(&fixture_claim(&action)));
    }
    if !matches!(action.move_, Action::Default | Action::Settle) {
        sign(&mut action, &keys[usize::from(seat.unwrap())]);
    }
    action
}

fn signed_scenario(input: Scenario) -> Result<SignedReplay, String> {
    let keys = keys(input.terms.buy_ins.len());
    let terms = hand_terms(&input.hand, input.terms, &keys);
    let mut hand = SignedHand::open(terms.clone())?;
    let mut events = Vec::with_capacity(input.events.len());
    for event in input.events {
        let action = prepared(&hand, event.seat, event.move_, &keys);
        assert_eq!(event.seq, action.seq);
        hand.apply(&action, &PublicFixtureEvidence)?;
        events.push(action);
    }
    Ok(SignedReplay {
        hand: terms,
        events,
    })
}

fn replayed(json: &str) -> Replay {
    let input = signed_scenario(scenario(json)).unwrap();
    replay(&input, &PublicFixtureEvidence).unwrap()
}

fn unchanged_on_rejection(
    hand: &mut SignedHand,
    action: &ActionEnvelope,
    verifier: &dyn EvidenceVerifier,
    expected: &str,
) {
    let previous = hand.state_hash().to_owned();
    let state = serde_json::to_vec(hand.state()).unwrap();
    let result = hand.apply(action, verifier).unwrap_err();
    assert!(result.contains(expected), "{result}");
    assert_eq!(previous, hand.state_hash());
    assert_eq!(state, serde_json::to_vec(hand.state()).unwrap());
}

#[test]
fn signed_e01_preserves_all_in_obligations_and_pays_once() {
    let result = replayed(E01);
    let before = &result.steps[5];
    assert_eq!(before.state.phase, Phase::Board);
    assert!(
        before
            .state
            .seats
            .iter()
            .all(|player| player.active && player.balance == 0)
    );
    assert_eq!(before.ledger.unresolved_contributions, 60_000);
    let terminal = result.steps.last().unwrap();
    assert_eq!(terminal.default.as_ref().unwrap().w, 60_000);
    assert_eq!(terminal.default.as_ref().unwrap().deduction, 240_000);
    assert_eq!(
        payout_totals(terminal),
        [310_000, 10_000, 310_000, 310_000, 310_000, 310_000]
    );
    assert_eq!(terminal.ledger.paid, 1_560_000);
    assert_eq!(terminal.state.escrow(), 0);
}

#[test]
fn signed_e02_keeps_fold_contributions_and_exact_successor_payouts() {
    let result = replayed(E02);
    let fold = &result.steps[3];
    assert_eq!(payout_totals(fold), [48_000, 0, 0]);
    assert_eq!(fold.state.seats[0].committed, 2_000);
    assert_eq!(fold.ledger.balances, 12_000);
    assert_eq!(fold.ledger.unresolved_contributions, 10_000);
    assert_eq!(fold.ledger.bonds, 80_000);
    assert_eq!(fold.ledger.paid, 48_000);
    assert_eq!(fold.state.obligor(), Some(1));
    assert_eq!(fold.state.escrow(), 102_000);
    let terminal = &result.steps[4];
    assert_eq!(payout_totals(terminal), [0, 40_000, 62_000]);
    assert_eq!(terminal.default.as_ref().unwrap().w, 22_000);
    assert_eq!(terminal.default.as_ref().unwrap().deduction, 6_000);
    assert_eq!(terminal.ledger.paid, 150_000);
    for step in &result.steps {
        assert_eq!(step.ledger.total(), result.initial.escrow());
    }
}

#[test]
fn vested_claims_and_fee_reserves_survive_default_without_entering_w() {
    let result = replayed(VESTED_DEFAULT);
    let before = &result.steps[7];
    assert_eq!(before.ledger.vested, 400);
    assert_eq!(before.ledger.fee_reserves, 15);
    assert_eq!(before.state.unresolved_game(), 503);
    let terminal = result.steps.last().unwrap();
    assert_eq!(terminal.default.as_ref().unwrap().w, 503);
    assert_eq!(terminal.paid_now[1].balance, 200);
    assert_eq!(terminal.paid_now[1].vested, 400);
    assert_eq!(terminal.paid_now[1].bond, 1404);
    assert_eq!(
        terminal
            .paid_now
            .iter()
            .map(|payment| payment.fee_reserve)
            .collect::<Vec<_>>(),
        [3, 5, 7]
    );
    assert_eq!(terminal.ledger.total(), before.ledger.total());
}

#[test]
fn betting_closes_before_the_uncalled_amount_and_side_pots_are_resolved() {
    let result = replayed(SIDE_POTS);
    let before = &result.steps[1];
    assert_eq!(before.state.phase, Phase::Betting);
    assert_eq!(before.state.seats[1].committed, 301);
    assert_eq!(before.ledger.vested, 0);
    assert!(before.paid_now.iter().all(|payment| payment.total() == 0));
    let terminal = result.steps.last().unwrap();
    assert_eq!(
        terminal
            .paid_now
            .iter()
            .map(|payment| payment.vested)
            .collect::<Vec<_>>(),
        [303, 400, 0]
    );
    assert_eq!(
        terminal
            .paid_now
            .iter()
            .map(|payment| payment.balance)
            .collect::<Vec<_>>(),
        [0, 0, 200]
    );
}

#[test]
fn legal_muck_and_clockwise_odd_chip_remain_distinct_from_mandatory_show() {
    let result = replayed(MUCK);
    let muck = &result.steps[15];
    assert!(!muck.state.seats[1].active);
    assert_eq!(muck.paid_now[1].total(), 495);
    let terminal = result.steps.last().unwrap();
    assert_eq!(
        terminal
            .paid_now
            .iter()
            .map(|payment| payment.vested)
            .collect::<Vec<_>>(),
        [7, 0, 8]
    );

    let mut required = scenario(SIDE_POTS);
    required.events.truncate(7);
    required.events[6].move_ = Action::MuckAndRetire;
    assert!(signed_scenario(required).unwrap_err().contains("mandatory"));
}

#[test]
fn short_all_ins_only_reopen_after_a_full_raise() {
    fn raise_plan(additional_all_in: u64, raise_to: u64) -> Scenario {
        let mut input = scenario(E01);
        input.terms.buy_ins = vec![500, 500, 500, 500, 130, additional_all_in];
        input.terms.bonds = vec![12_000; 6];
        input.terms.small_blind = 25;
        input.terms.big_blind = 50;
        input.events = [
            (3, Action::RaiseTo { total: 100 }),
            (4, Action::AllIn),
            (5, Action::AllIn),
            (0, Action::Call),
            (1, Action::Call),
            (2, Action::Call),
            (3, Action::RaiseTo { total: raise_to }),
        ]
        .into_iter()
        .enumerate()
        .map(|(index, (seat, move_))| ScenarioEvent {
            seq: index as u32 + 1,
            seat: Some(seat),
            move_,
        })
        .collect();
        input
    }
    assert!(
        signed_scenario(raise_plan(149, 200))
            .unwrap_err()
            .contains("unreopened")
    );
    assert!(
        signed_scenario(raise_plan(150, 199))
            .unwrap_err()
            .contains("invalid")
    );
    assert!(signed_scenario(raise_plan(150, 200)).is_ok());
}

#[test]
fn signed_replay_is_deterministic_and_rejects_stale_duplicate_and_wrong_sequence() {
    let input = signed_scenario(scenario(E02)).unwrap();
    let first = replay(&input, &PublicFixtureEvidence).unwrap();
    let second = replay(&input, &PublicFixtureEvidence).unwrap();
    assert_eq!(
        serde_json::to_vec(&first).unwrap(),
        serde_json::to_vec(&second).unwrap()
    );
    let mut hand = SignedHand::open(input.hand).unwrap();
    unchanged_on_rejection(
        &mut hand,
        &input.events[1],
        &PublicFixtureEvidence,
        "out-of-order",
    );
    hand.apply(&input.events[0], &PublicFixtureEvidence)
        .unwrap();
    unchanged_on_rejection(
        &mut hand,
        &input.events[0],
        &PublicFixtureEvidence,
        "duplicate",
    );
    let mut stale = input.events[1].clone();
    stale.previous = first.initial_hash;
    unchanged_on_rejection(&mut hand, &stale, &PublicFixtureEvidence, "stale");
    for event in &input.events[1..] {
        hand.apply(event, &PublicFixtureEvidence).unwrap();
    }
    unchanged_on_rejection(
        &mut hand,
        &input.events[4],
        &PublicFixtureEvidence,
        "duplicate",
    );
    assert_eq!(hand.state().ledger().paid, 150_000);
}

#[test]
fn signatures_bind_the_actor_payload_and_canonical_key() {
    let input = signed_scenario(scenario(E02)).unwrap();
    let keys = keys(input.hand.roster.len());
    let mut hand = SignedHand::open(input.hand).unwrap();
    let original = &input.events[0];
    let mut wrong_key = original.clone();
    sign(&mut wrong_key, &keys[1]);
    unchanged_on_rejection(&mut hand, &wrong_key, &PublicFixtureEvidence, "signature");
    let mut other_seat = original.clone();
    other_seat.seat = Some(1);
    sign(&mut other_seat, &keys[1]);
    unchanged_on_rejection(&mut hand, &other_seat, &PublicFixtureEvidence, "obligor");
    let mut other_action = original.clone();
    other_action.move_ = Action::RaiseTo { total: 4_000 };
    unchanged_on_rejection(
        &mut hand,
        &other_action,
        &PublicFixtureEvidence,
        "signature",
    );
    let mut malformed = original.clone();
    malformed.signature = original
        .signature
        .as_ref()
        .map(|value| value.to_uppercase());
    unchanged_on_rejection(
        &mut hand,
        &malformed,
        &PublicFixtureEvidence,
        "hex encoding",
    );
    let signature: Signature = keys[0].sign(&original.signing_bytes());
    let (r, s) = signature.split_scalars();
    let high_s = Signature::from_scalars(r.to_bytes(), (-s.as_ref()).to_bytes()).unwrap();
    let mut malleated = original.clone();
    malleated.signature = Some(hex(high_s.to_bytes().as_ref()));
    unchanged_on_rejection(
        &mut hand,
        &malleated,
        &PublicFixtureEvidence,
        "noncanonical",
    );
    hand.apply(original, &PublicFixtureEvidence).unwrap();
}

#[test]
fn changing_funding_terms_roster_or_network_invalidates_old_signatures() {
    type Change = fn(&mut HandTerms);
    let changes: [Change; 8] = [
        |input| input.funding.vout += 1,
        |input| input.funding.txid = "23".repeat(32),
        |input| input.hand_nonce = "ba".repeat(32),
        |input| input.table_id = "12".repeat(32),
        |input| input.network = Network::Mainnet,
        |input| input.roster[0].payout_script = "51".into(),
        |input| input.settlement_policy = "alternate".into(),
        |input| input.terms.fee_reserves[0] += 1,
    ];
    let input = signed_scenario(scenario(E02)).unwrap();
    for mutate in changes {
        let mut terms = input.hand.clone();
        mutate(&mut terms);
        let mut hand = SignedHand::open(terms).unwrap();
        let event = &input.events[0];
        unchanged_on_rejection(&mut hand, event, &PublicFixtureEvidence, "foreign hand");
        let mut rebound = event.clone();
        rebound.hand_id = hand.hand_id().to_owned();
        rebound.previous = hand.state_hash().to_owned();
        unchanged_on_rejection(&mut hand, &rebound, &PublicFixtureEvidence, "signature");
    }
    let mut duplicate = input.hand;
    duplicate.roster[1].identity_key = duplicate.roster[0].identity_key.clone();
    assert_eq!(
        SignedHand::open(duplicate).err().unwrap(),
        "duplicate seat identity key"
    );
}

#[test]
fn player_signatures_and_bare_commitments_do_not_authorize_proofs_or_timeout() {
    let input = signed_scenario(scenario(E02)).unwrap();
    let keys = keys(input.hand.roster.len());
    let mut hand = SignedHand::open(input.hand).unwrap();
    for event in &input.events[..3] {
        hand.apply(event, &RejectExternalEvidence).unwrap();
    }
    let fold = &input.events[3];
    unchanged_on_rejection(
        &mut hand,
        fold,
        &RejectExternalEvidence,
        "external evidence verifier",
    );
    let mut changed_claim = fold.clone();
    changed_claim.evidence_id = Some("ab".repeat(32));
    sign(&mut changed_claim, &keys[0]);
    unchanged_on_rejection(
        &mut hand,
        &changed_claim,
        &PublicFixtureEvidence,
        "not bound",
    );
    hand.apply(fold, &PublicFixtureEvidence).unwrap();
    let default = &input.events[4];
    unchanged_on_rejection(
        &mut hand,
        default,
        &RejectExternalEvidence,
        "external evidence verifier",
    );
    let mut signed_default = default.clone();
    sign(&mut signed_default, &keys[1]);
    unchanged_on_rejection(
        &mut hand,
        &signed_default,
        &PublicFixtureEvidence,
        "does not take",
    );
    let mut no_evidence = default.clone();
    no_evidence.evidence_id = None;
    unchanged_on_rejection(
        &mut hand,
        &no_evidence,
        &PublicFixtureEvidence,
        "missing evidence",
    );
}

#[test]
fn default_coalition_comparisons_use_net_receipts_in_both_signed_traces() {
    for json in [E01, E02, VESTED_DEFAULT] {
        let result = replayed(json);
        let terminal = result.steps.last().unwrap();
        let before = &result.steps[result.steps.len() - 2].state;
        let default = terminal.default.as_ref().unwrap();
        let n = before.seats.len();
        for coalition in 0..(1 << n) {
            if coalition & (1 << default.seat) == 0 {
                continue;
            }
            let remaining_net: i128 = (0..n)
                .filter(|seat| coalition & (1 << seat) != 0)
                .map(|seat| {
                    let fixed = &before.seats[seat];
                    i128::from(terminal.paid_now[seat].total())
                        - i128::from(fixed.bond + fixed.vested + fixed.fee_reserve)
                })
                .sum();
            let has_outsider =
                (0..n).any(|seat| coalition & (1 << seat) == 0 && before.seats[seat].active);
            let minimum_normal = if has_outsider {
                0
            } else {
                i128::from(default.w)
            };
            assert!(remaining_net <= minimum_normal);
        }
    }
}

fn payout_totals(step: &Step) -> Vec<u64> {
    step.paid_now
        .iter()
        .map(|payment| payment.total())
        .collect()
}

#[test]
fn a_river_fold_with_no_unopened_public_slots_remains_a_signed_player_move() {
    let input = signed_scenario(scenario(MUCK)).unwrap();
    let keys = keys(input.hand.roster.len());
    let mut hand = SignedHand::open(input.hand).unwrap();
    for event in &input.events[..12] {
        hand.apply(event, &PublicFixtureEvidence).unwrap();
    }
    let action = prepared(
        &hand,
        Some(1),
        Action::FoldAndRelease { slots: vec![] },
        &keys,
    );
    assert!(action.evidence_id.is_none());
    let step = hand.apply(&action, &RejectExternalEvidence).unwrap();
    assert!(!step.state.seats[1].active);
    assert_eq!(step.ledger.total(), 1500);
}

#[test]
fn public_external_signatures_replay_through_the_cli() {
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("fixtures")
        .join("signed-e02-prefix.json");
    let output = std::process::Command::new(env!("CARGO_BIN_EXE_poker-rules-replay"))
        .arg(path)
        .output()
        .unwrap();
    assert!(output.status.success(), "{:?}", output.stderr);
    let result: serde_json::Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(
        result["hand_id"],
        "a5c4f953732de8f00f1e85500c4c4c56b84163a0165e09b37ca1042708cff892"
    );
    assert_eq!(
        result["initial_hash"],
        "2b5f89de6fe479355c129abcaab1afb1d5d037b420358319e75a964238ac96dc"
    );
    assert_eq!(
        result["steps"][0]["state_hash"],
        "f6258ab6732d5c0badd3b42a89ccef18c02a06717cd69c6475340e13c9edf03b"
    );
    assert_eq!(
        result["steps"][2]["state_hash"],
        "c389d550662ba2ea42a39aff907b23035fb824a68c5215d287fea38fc722156d"
    );
    assert_eq!(result["steps"][2]["ledger"]["paid"], 0);
}
