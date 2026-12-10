#![cfg(feature = "public-fixtures")]

use mosaic_poker_core::{Fixture, replay};

#[test]
fn e02_fold_then_default_preserves_the_folders_bet_and_pays_once() {
    let fixture: Fixture = serde_json::from_str(include_str!("../fixtures/e02.json")).unwrap();
    let result = replay(&fixture).unwrap();
    let fold = &result.steps[3];
    assert_eq!(fold.paid_now[0].balance, 8000);
    assert_eq!(fold.paid_now[0].bond, 40000);
    assert_eq!(fold.state.seats[0].committed, 2000);
    assert_eq!(fold.state.obligor(), Some(1));
    assert_eq!(fold.state.unresolved_game(), 22000);
    assert_eq!(fold.state.escrow(), 102000);
    let end = &result.steps[4];
    assert_eq!(
        end.paid_now.iter().map(|p| p.total()).collect::<Vec<_>>(),
        [0, 40000, 62000]
    );
    assert_eq!(end.paid_now[1].balance, 6000);
    assert_eq!(end.paid_now[1].bond, 34000);
    assert_eq!(end.paid_now[2].game, 22000);
    assert_eq!(end.state.escrow(), 0);
}

use mosaic_poker_core::{Action, Event, Phase, Replay};

fn fixture(json: &str) -> Fixture {
    serde_json::from_str(json).unwrap()
}

fn replayed(json: &str) -> Replay {
    replay(&fixture(json)).unwrap()
}

#[test]
fn e01_six_all_in_seats_stay_eligible_for_default() {
    let result = replayed(include_str!("../fixtures/e01.json"));
    let before = &result.steps[5].state;
    assert_eq!(before.phase, Phase::Board);
    assert!(
        before
            .seats
            .iter()
            .all(|player| player.active && player.balance == 0)
    );
    let terminal = result.steps.last().unwrap();
    assert_eq!(terminal.default.as_ref().unwrap().w, 60_000);
    assert_eq!(terminal.default.as_ref().unwrap().deduction, 240_000);
    assert_eq!(
        terminal
            .paid_now
            .iter()
            .map(|p| p.total())
            .collect::<Vec<_>>(),
        [310_000, 10_000, 310_000, 310_000, 310_000, 310_000]
    );
    assert_eq!(terminal.state.paid_total, 1_560_000);
}

#[test]
fn distinct_winners_take_main_and_side_pots_and_excess_stays_with_owner() {
    let result = replayed(include_str!("../fixtures/side-pots.json"));
    assert_eq!(result.steps[1].state.seats[1].committed, 301);
    assert_eq!(result.steps[1].state.seats[1].vested, 0);
    let amounts = &result.steps.last().unwrap().paid_now;
    assert_eq!(
        amounts.iter().map(|p| p.vested).collect::<Vec<_>>(),
        [303, 400, 0]
    );
    assert_eq!(
        amounts.iter().map(|p| p.balance).collect::<Vec<_>>(),
        [0, 0, 200]
    );
}

#[test]
fn an_already_vested_side_pot_survives_the_owners_default() {
    let result = replayed(include_str!("../fixtures/vested-default.json"));
    let before = &result.steps[7].state;
    assert_eq!(before.seats[1].vested, 400);
    assert_eq!(before.unresolved_game(), 503);
    let terminal = result.steps.last().unwrap();
    assert_eq!(terminal.paid_now[0].game, 503);
    assert_eq!(terminal.paid_now[1].balance, 200);
    assert_eq!(terminal.paid_now[1].vested, 400);
    assert_eq!(terminal.paid_now[1].bond, 1404);
    assert_eq!(terminal.paid_now[2].total(), 7);
    assert_eq!(
        terminal
            .paid_now
            .iter()
            .map(|p| p.fee_reserve)
            .collect::<Vec<_>>(),
        [3, 5, 7]
    );
}

#[test]
fn legal_muck_retires_player_and_odd_chip_follows_clockwise_order() {
    let result = replayed(include_str!("../fixtures/muck-odd-chip.json"));
    let muck = &result.steps[15];
    assert!(!muck.state.seats[1].active);
    assert_eq!(muck.paid_now[1].total(), 495);
    assert_eq!(muck.state.obligor(), Some(2));
    let terminal = result.steps.last().unwrap();
    assert_eq!(
        terminal
            .paid_now
            .iter()
            .map(|p| p.vested)
            .collect::<Vec<_>>(),
        [7, 0, 8]
    );

    let mut required = fixture(include_str!("../fixtures/side-pots.json"));
    required.events.truncate(7);
    required.events[6].move_ = Action::MuckAndRetire;
    assert!(replay(&required).unwrap_err().contains("mandatory"));
}

#[test]
fn fold_rejects_missing_duplicate_extra_and_unopened_private_slots() {
    for slots in [
        vec![7, 8, 9, 11],
        vec![7, 8, 9, 11, 11],
        vec![7, 8, 9, 11, 13, 15],
        vec![0, 8, 9, 11, 13],
    ] {
        let mut input = fixture(include_str!("../fixtures/e02.json"));
        input.events[3].move_ = Action::FoldAndRelease { slots };
        assert!(
            replay(&input)
                .unwrap_err()
                .contains("exactly the unopened public slots")
        );
    }
}

#[test]
fn replay_bytes_are_identical_and_stale_or_unbound_events_fail() {
    let input = fixture(include_str!("../fixtures/e02.json"));
    let first = replay(&input).unwrap();
    assert_eq!(
        serde_json::to_vec(&first).unwrap(),
        serde_json::to_vec(&replay(&input).unwrap()).unwrap()
    );

    let mut invalid = input.clone();
    invalid.events[4].previous = Some(first.initial_hash.clone());
    assert!(replay(&invalid).unwrap_err().contains("stale"));
    invalid = input.clone();
    invalid.events.push(invalid.events[4].clone());
    assert!(replay(&invalid).unwrap_err().contains("duplicate"));
    invalid.events[0].previous = Some(first.initial_hash);
    invalid.hand = "wrong-hand".into();
    assert!(replay(&invalid).unwrap_err().contains("stale"));
}

fn raises_to_test(additional_all_in: u64) -> Fixture {
    let mut input = fixture(include_str!("../fixtures/e01.json"));
    input.terms.buy_ins = vec![500, 500, 500, 500, 130, additional_all_in];
    input.terms.bonds = vec![12_000; 6];
    input.terms.small_blind = 25;
    input.terms.big_blind = 50;
    let moves = [
        (3, Action::RaiseTo { total: 100 }),
        (4, Action::AllIn),
        (5, Action::AllIn),
        (0, Action::Call),
        (1, Action::Call),
        (2, Action::Call),
        (3, Action::RaiseTo { total: 200 }),
    ];
    input.events = moves
        .into_iter()
        .enumerate()
        .map(|(i, (seat, move_))| Event {
            seq: (i + 1) as u32,
            seat: Some(seat),
            previous: None,
            move_,
        })
        .collect();
    input
}

#[test]
fn cumulative_short_all_ins_only_reopen_an_entire_raise() {
    assert!(
        replay(&raises_to_test(149))
            .unwrap_err()
            .contains("unreopened")
    );
    let first_legal = raises_to_test(150);
    assert!(replay(&first_legal).is_ok());
    let mut below_minimum = first_legal;
    below_minimum.events[6].move_ = Action::RaiseTo { total: 199 };
    assert!(replay(&below_minimum).unwrap_err().contains("invalid"));
}

#[test]
fn discloses_the_h1_two_to_six_seat_default_conservation_and_coalition_bound() {
    // Abstract ledger exploration, distinct from the legal NLHE event fixtures.
    let mut states = 0;
    let mut coalitions = 0;
    for n in 2..=6 {
        for contribution_digits in 0usize..3usize.pow(n) {
            let p: Vec<_> = (0..n)
                .map(|i| (contribution_digits / 3usize.pow(i)) % 3)
                .collect();
            for active in 0u32..(1 << n) {
                let m = active.count_ones() as usize;
                if m < 2 {
                    continue;
                }
                let b: Vec<_> = (0..n as usize)
                    .map(|i| if active & (1 << i) != 0 { 2 - p[i] } else { 0 })
                    .collect();
                let w = p.iter().sum::<usize>() + b.iter().sum::<usize>();
                for (k, &balance) in b.iter().enumerate().filter(|(k, _)| active & (1 << k) != 0) {
                    let r = (m - 2) * w + balance;
                    assert_eq!(w + r, (m - 1) * w + balance);
                    assert!(r <= (n as usize - 2) * 2 * n as usize + 2);
                    states += 1;
                    let mut left = active;
                    while left != 0 {
                        if left & (1 << k) != 0 {
                            let mut payouts = 0isize;
                            for (i, _) in b.iter().enumerate().filter(|(i, _)| left & (1 << i) != 0)
                            {
                                payouts += if i == k {
                                    balance as isize - r as isize
                                } else {
                                    w as isize
                                };
                            }
                            let h = (active ^ left).count_ones();
                            // Among legal nonnegative partitions of W the coalition's
                            // minimum is zero if any outsiders exist, otherwise W.
                            assert!(payouts <= if h == 0 { w as isize } else { 0 });
                            coalitions += 1;
                        }
                        left = (left - 1) & active;
                    }
                }
            }
        }
    }
    println!("abstract default states={states}; coalition minimum comparisons={coalitions}");
    assert!(states > 100_000);
}

#[test]
fn raise_over_short_opening_adds_a_full_big_blind() {
    let mut input = fixture(include_str!("../fixtures/muck-odd-chip.json"));
    input.terms.buy_ins[1] = 3;
    input.events.truncate(6);
    input.events[4].move_ = Action::AllIn;
    input.events[5].move_ = Action::RaiseTo { total: 2 };
    assert!(replay(&input).unwrap_err().contains("invalid"));
    input.events[5].move_ = Action::RaiseTo { total: 3 };
    assert!(replay(&input).is_ok());
}
