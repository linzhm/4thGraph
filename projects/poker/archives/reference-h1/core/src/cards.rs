pub(crate) fn rank_seven(board: &[u8], hand: [u8; 2]) -> [u8; 6] {
    let cards: Vec<_> = board.iter().copied().chain(hand).collect();
    let mut best = [0; 6];
    for first in 0..7 {
        for second in first + 1..7 {
            let mut five = [0; 5];
            for (index, card) in cards
                .iter()
                .copied()
                .enumerate()
                .filter(|(i, _)| *i != first && *i != second)
                .map(|(_, card)| card)
                .enumerate()
            {
                five[index] = card;
            }
            best = best.max(rank_five(five));
        }
    }
    best
}

fn rank_five(cards: [u8; 5]) -> [u8; 6] {
    let flush = cards.iter().all(|&card| card / 13 == cards[0] / 13);
    let mut counts = [0; 15];
    for card in cards {
        counts[usize::from(card % 13 + 2)] += 1;
    }
    let straight = (5..=14)
        .rev()
        .find(|&high| (high - 4..=high).all(|rank| counts[if rank == 1 { 14 } else { rank }] > 0));
    let mut groups: Vec<_> = (2..=14)
        .filter(|&r| counts[r] > 0)
        .map(|r| (counts[r], r as u8))
        .collect();
    groups.sort_unstable_by(|a, b| b.cmp(a));
    let category = match (flush, straight, groups[0].0, groups[1].0) {
        (true, Some(high), _, _) => return [8, high as u8, 0, 0, 0, 0],
        (_, _, 4, _) => 7,
        (_, _, 3, 2) => 6,
        (true, _, _, _) => 5,
        (_, Some(high), _, _) => return [4, high as u8, 0, 0, 0, 0],
        (_, _, 3, _) => 3,
        (_, _, 2, 2) => 2,
        (_, _, 2, _) => 1,
        _ => 0,
    };
    let mut result = [0; 6];
    result[0] = category;
    for (i, (_, rank)) in groups.into_iter().enumerate() {
        result[i + 1] = rank;
    }
    result
}
