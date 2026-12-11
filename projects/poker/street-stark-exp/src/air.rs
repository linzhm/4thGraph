use p3_air::{Air, AirBuilder, BaseAir, WindowAccess};
use p3_baby_bear::BabyBear as F;
use p3_field::{Field, PrimeCharacteristicRing};
use p3_matrix::dense::RowMajorMatrix;

use crate::statement::*;

const PENDING: usize = STATE;
const ACTOR: usize = PENDING + SEATS;
const CHIPS: usize = ACTOR + SEATS;
const CHIPS_INV: usize = CHIPS + SEATS;
const SLOT: usize = CHIPS_INV + SEATS;
const RAISE: usize = SLOT + ACTIONS + SEATS;
const TOP: usize = RAISE + 1;
const CLOSE_TOP: usize = TOP + 1;
const TIED_INV: usize = CLOSE_TOP + 1;
const FLAGS: usize = TIED_INV + 1;
const INV: usize = FLAGS + SEATS;
const PAID: usize = INV + SEATS;
const REFUND_INV: usize = PAID + SEATS;
const RANGE: usize = REFUND_INV + SEATS;
pub const WIDTH: usize = RANGE + SEATS * BITS;

pub struct StreetAir;

impl BaseAir<F> for StreetAir {
    fn width(&self) -> usize {
        WIDTH
    }
    fn num_public_values(&self) -> usize {
        PUBLIC
    }
}

impl<AB: AirBuilder<F = F>> Air<AB> for StreetAir {
    fn eval(&self, builder: &mut AB) {
        let main = builder.main();
        let row = main.current_slice();
        let next = main.next_slice();
        let p = builder.public_values().to_vec();
        let expr = |i: usize| -> AB::Expr { row[i].into() };
        let value = |i: usize| -> AB::Expr { p[i].into() };
        let int = |n| AB::Expr::from_usize(n);
        let one = int(1);
        for i in 0..STATE {
            builder.when_first_row().assert_eq(row[i], p[START + i]);
            builder.when_last_row().assert_eq(row[i], p[END + i]);
        }
        for s in 0..ACTIONS + SEATS {
            builder
                .when_first_row()
                .assert_eq(row[SLOT + s], int(usize::from(s == 0)));
            let previous = if s == 0 { int(0) } else { expr(SLOT + s - 1) };
            builder
                .when_transition()
                .assert_eq(next[SLOT + s], previous);
        }
        let active: AB::Expr = (0..ACTIONS)
            .map(|i| {
                // Count is a decoded public integer from 1 to 16. Action actors are
                // 0..5, so use the nonzero target as the activity marker. A valid
                // active row always increases the actor's wager by at least one.
                expr(SLOT + i) * value(MOVES + 2 * i + 1) * expr(INV)
            })
            .sum();
        let target: AB::Expr = (0..ACTIONS)
            .map(|i| expr(SLOT + i) * value(MOVES + 2 * i + 1))
            .sum();
        let actor: AB::Expr = (0..ACTIONS)
            .map(|i| expr(SLOT + i) * value(MOVES + 2 * i))
            .sum();
        // Enforce exact count using the running number of non-padding rows.
        // TOP is the running action count until the final row, including padding.
        builder.assert_bool(active.clone());
        builder.assert_zero(target.clone() * (one.clone() - active.clone()));
        builder.when_first_row().assert_zero(row[TOP]);
        builder
            .when_transition()
            .assert_eq(next[TOP], expr(TOP) + active.clone());
        builder.when_last_row().assert_eq(row[TOP], p[0]);
        builder.when(active.clone()).assert_eq(row[0], actor);

        let pending: AB::Expr = (0..SEATS).map(|s| expr(PENDING + s) * int(1 << s)).sum();
        let actors: AB::Expr = (0..SEATS).map(|s| expr(ACTOR + s)).sum();
        builder.assert_eq(row[3], pending);
        builder.assert_bool(actors.clone());
        let actor_index: AB::Expr = (0..SEATS).map(|s| expr(ACTOR + s) * int(s)).sum();
        builder.assert_eq(
            row[0],
            actor_index + (one.clone() - actors.clone()) * int(6),
        );
        builder.assert_zero((one.clone() - actors.clone()) * expr(3));
        builder.when(active.clone()).assert_one(actors);
        for s in 0..SEATS {
            let responding = expr(PENDING + s);
            let acting = expr(ACTOR + s);
            let chips = expr(CHIPS + s);
            let remain = value(3 + s) - expr(4 + s);
            builder.assert_bool(responding.clone());
            builder.assert_bool(acting.clone());
            builder.assert_bool(chips.clone());
            builder.assert_zero(acting.clone() * (one.clone() - responding.clone()));
            builder.assert_zero(responding.clone() * (one.clone() - chips.clone()));
            builder.assert_eq(remain.clone() * expr(CHIPS_INV + s), chips.clone());
            builder.assert_zero(remain * (one.clone() - chips.clone()));
        }

        let raise = expr(RAISE);
        builder.assert_bool(raise.clone());
        builder.assert_zero(raise.clone() * (one.clone() - active.clone()));
        let call = active.clone() - raise.clone();
        let cap: AB::Expr = (0..SEATS).map(|s| expr(ACTOR + s) * value(3 + s)).sum();
        let wager: AB::Expr = (0..SEATS).map(|s| expr(ACTOR + s) * expr(4 + s)).sum();
        let price = expr(1);
        let increment = expr(2);
        builder
            .when(call.clone())
            .assert_zero((target.clone() - price.clone()) * (target.clone() - cap.clone()));
        let gaps = [
            target.clone() - wager - one.clone(),
            cap - target.clone(),
            price.clone() - target.clone(),
            target.clone() - price.clone() - increment.clone(),
        ];
        let range = std::array::from_fn::<_, SEATS, _>(|s| {
            let start = RANGE + s * BITS;
            for &bit in &row[start..start + BITS] {
                builder.assert_bool(bit);
            }
            (0..BITS)
                .map(|i| expr(start + i) * int(1 << i))
                .sum::<AB::Expr>()
        });
        for (i, gate) in [active.clone(), active.clone(), call.clone(), raise.clone()]
            .into_iter()
            .enumerate()
        {
            builder
                .when(gate)
                .assert_eq(range[i].clone(), gaps[i].clone());
        }
        let opponents_with_chips: AB::Expr = (0..SEATS)
            .map(|s| (one.clone() - expr(ACTOR + s)) * expr(CHIPS + s))
            .sum();
        builder
            .when(raise.clone())
            .assert_one(opponents_with_chips * expr(PAID));
        let idle = one.clone() - active.clone();
        let mut transition = builder.when_transition();
        transition.assert_eq(
            next[1],
            price.clone() + raise.clone() * (target.clone() - price.clone()),
        );
        transition.assert_eq(
            next[2],
            increment.clone() + raise.clone() * (target.clone() - price - increment),
        );
        transition.when(idle.clone()).assert_eq(next[0], row[0]);
        for s in 0..SEATS {
            let acted = expr(ACTOR + s);
            let still_pending = expr(PENDING + s);
            transition.assert_eq(
                next[4 + s],
                expr(4 + s) + active.clone() * acted.clone() * (target.clone() - expr(4 + s)),
            );
            transition.assert_eq(
                next[PENDING + s],
                idle.clone() * still_pending.clone()
                    + (one.clone() - acted.clone())
                        * (raise.clone() * expr(CHIPS + s) + call.clone() * still_pending),
            );
            for distance in 1..SEATS {
                let skipped = (s + distance) % SEATS;
                for offset in distance + 1..=SEATS {
                    let later = (s + offset) % SEATS;
                    transition
                        .when(active.clone() * acted.clone())
                        .assert_zero(next[ACTOR + later] * next[PENDING + skipped]);
                }
            }
        }

        // Public close plan. These rows follow all action slots, while the
        // final wagers stay fixed. Each tier classifies all six contributors.
        let mut tier_gate = int(0);
        let mut cap = int(0);
        let mut floor = int(0);
        let mut amount = int(0);
        let mut mask = int(0);
        for t in 0..SEATS {
            let i = POTS + 3 * t;
            let slot = expr(SLOT + ACTIONS + t);
            cap += slot.clone() * value(i);
            if t > 0 {
                floor += slot.clone() * value(i - 3);
            }
            amount += slot.clone() * value(i + 1);
            mask += slot.clone() * value(i + 2);
            tier_gate += slot;
        }
        // A zero cap represents canonical zero padding; masking it avoids
        // creating a phantom tier containing the zero-contribution seats.
        let tier = cap.clone() * expr(INV + 1);
        builder
            .when(tier_gate)
            .assert_zero(cap.clone() * (one.clone() - tier.clone()));
        builder.assert_bool(tier.clone());
        let cohort: AB::Expr = (0..SEATS).map(|s| expr(FLAGS + s) * int(1 << s)).sum();
        let contributors: AB::Expr = (0..SEATS).map(|s| expr(FLAGS + s)).sum();
        builder.when(tier.clone()).assert_eq(cohort, mask);
        builder
            .when(tier.clone())
            .assert_eq((cap.clone() - floor) * contributors, amount);
        let tier_is_a_contribution = (0..SEATS).fold(one.clone(), |acc, s| {
            acc * (value(PLAN_SEATS + 3 * s) - cap.clone())
        });
        builder
            .when(tier.clone())
            .assert_zero(tier_is_a_contribution);
        for (s, distance) in range.iter().enumerate() {
            let eligible = expr(FLAGS + s);
            builder.assert_bool(eligible.clone());
            let matched = value(PLAN_SEATS + 3 * s);
            builder.when(tier.clone()).assert_eq(
                distance.clone(),
                eligible.clone() * (matched.clone() - cap.clone())
                    + (one.clone() - eligible) * (cap.clone() - matched - one.clone()),
            );
        }

        // The last row checks the refund. A unique returned excess leaves the
        // refunded seat tied for the maximum with at least one other seat.
        let top = expr(CLOSE_TOP);
        let close = value(1);
        let mut terminal = builder.when(builder.is_last_row() * close);
        let mut refunded = int(0);
        let mut tied = int(0);
        for (s, distance) in range.iter().enumerate() {
            let i = PLAN_SEATS + 3 * s;
            let refund = value(i + 2);
            let matched = value(i);
            let street = expr(4 + s);
            let adjusted = street.clone() - refund.clone();
            let difference = top.clone() - adjusted.clone();
            let at_top = expr(FLAGS + s);
            let got_refund = expr(PAID + s);
            terminal.assert_eq(distance.clone(), difference.clone());
            terminal.assert_eq(
                difference.clone() * expr(INV + s),
                one.clone() - at_top.clone(),
            );
            terminal.assert_zero(difference * at_top.clone());
            terminal.assert_bool(got_refund.clone());
            terminal.assert_eq(refund.clone() * expr(REFUND_INV + s), got_refund.clone());
            terminal.assert_zero(refund * (one.clone() - got_refund.clone()));
            terminal.assert_zero(got_refund.clone() * (one.clone() - at_top.clone()));
            terminal.assert_eq(matched.clone(), value(9 + s) + adjusted.clone());
            terminal.assert_eq(value(i + 1), value(3 + s) - adjusted);
            terminal.assert_zero((one.clone() - at_top.clone()) * value(i + 1));
            let all_caps = (0..SEATS).fold(matched.clone(), |acc, t| {
                acc * (matched.clone() - value(POTS + 3 * t))
            });
            terminal.assert_zero(all_caps);
            refunded += got_refund;
            tied += at_top;
        }
        terminal.assert_bool(refunded);
        terminal.assert_one((tied.clone() - one) * tied * expr(TIED_INV));
    }
}

fn bits(row: &mut [F], offset: usize, n: i64) {
    for i in 0..BITS {
        row[RANGE + offset * BITS + i] = F::from_bool((n >> i) & 1 == 1);
    }
}

fn inv(value: F) -> F {
    value.try_inverse().unwrap_or(F::ZERO)
}

/// Add field witnesses to the states emitted by Forth. Inconsistent witnesses
/// still reach Plonky3 in release builds and must fail proof verification.
pub fn matrix(states: &[u64], p: &[u64]) -> RowMajorMatrix<F> {
    let mut trace = F::zero_vec(ROWS * WIDTH);
    let mut count = 0;
    for (r, row) in trace.chunks_exact_mut(WIDTH).enumerate() {
        let start = r.min(ACTIONS) * STATE;
        let state = &states[start..start + STATE];
        row[..STATE].copy_from_slice(&fields(state));
        if r < ACTIONS + SEATS {
            row[SLOT + r] = F::ONE;
        }
        row[TOP] = F::from_usize(count);
        let actor = state[0] as usize;
        let mut opponents = 0;
        for s in 0..SEATS {
            let remaining = F::from_u64(p[3 + s]) - F::from_u64(state[4 + s]);
            row[PENDING + s] = F::from_bool(state[3] & (1 << s) != 0);
            row[ACTOR + s] = F::from_bool(actor == s);
            row[CHIPS + s] = F::from_bool(remaining != F::ZERO);
            row[CHIPS_INV + s] = inv(remaining);
            opponents += usize::from(remaining != F::ZERO && s != actor);
        }
        if r < ACTIONS {
            let target = p[MOVES + 2 * r + 1] as i64;
            if target > 0 {
                count += 1;
                row[INV] = inv(F::from_i64(target));
                let price = state[1] as i64;
                let increase = target > price;
                row[RAISE] = F::from_bool(increase);
                if actor < SEATS {
                    bits(row, 0, target - state[4 + actor] as i64 - 1);
                    bits(row, 1, p[3 + actor] as i64 - target);
                }
                if increase {
                    bits(row, 3, target - price - state[2] as i64);
                    row[PAID] = inv(F::from_usize(opponents));
                } else {
                    bits(row, 2, price - target);
                }
            }
        } else if r < ACTIONS + SEATS {
            let tier = r - ACTIONS;
            let cap = p[POTS + 3 * tier] as i64;
            if cap > 0 {
                row[INV + 1] = inv(F::from_i64(cap));
                for s in 0..SEATS {
                    let matched = p[PLAN_SEATS + 3 * s] as i64;
                    let delta = matched - cap;
                    row[FLAGS + s] = F::from_bool(delta >= 0);
                    bits(row, s, if delta >= 0 { delta } else { -delta - 1 });
                }
            }
        } else if r == ROWS - 1 && p[1] == 1 {
            let adjusted = std::array::from_fn::<_, SEATS, _>(|s| {
                state[4 + s] as i64 - p[PLAN_SEATS + 3 * s + 2] as i64
            });
            let top = *adjusted.iter().max().expect("six seats");
            row[CLOSE_TOP] = F::from_i64(top);
            let mut tied = 0;
            for (s, wager) in adjusted.into_iter().enumerate() {
                let difference = top - wager;
                let refund = F::from_u64(p[PLAN_SEATS + 3 * s + 2]);
                row[PAID + s] = F::from_bool(refund != F::ZERO);
                row[FLAGS + s] = F::from_bool(difference == 0);
                row[INV + s] = inv(F::from_i64(difference));
                bits(row, s, difference);
                tied += usize::from(difference == 0);
                row[REFUND_INV + s] = inv(refund);
            }
            let tied = F::from_usize(tied);
            row[TIED_INV] = inv(tied * (tied - F::ONE));
        }
    }
    RowMajorMatrix::new(trace, WIDTH)
}
