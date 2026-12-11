\ Canonical Hold'em showdown and pot allocation for the Forth WASM client.
create five-cards 5 allot
create rank-counts 15 allot
create showdown-cards 7 allot
create contributed 72 allot
create uncommitted 72 allot
create hand-scores 72 allot
create pot-winnings 72 allot
create showdown-seen 8 allot
2100000000000000 constant money-limit

: count-groups ( size groups -- count ) { size groups -- }
    15 2 do rank-counts i + c@ size = if groups 1+ to groups then loop
    groups ;

: rank-groups ( packed written -- ranks ) { packed written -- }
    4 0 do
        15 2 do
            rank-counts 16 i - + c@ 4 j - = if
                packed 4 lshift 16 i - or to packed
                written 1+ to written
            then
        loop
    loop
    packed 5 written - 4 * lshift ;

: rank-mask ( mask -- mask ) { mask -- }
    15 2 do rank-counts i + c@ if mask 1 i lshift or to mask then loop
    mask ;

: straight-high ( mask -- rank ) { mask -- }
    10 0 do
        31 10 i - lshift mask over and = if 14 i - exit then
    loop
    mask 16444 and 16444 = if 5 else 0 then ;

: flush-five ( cards flush -- flag ) { cards flush -- }
    5 1 do
        cards i + c@ 13 / cards c@ 13 / <> if 0 to flush then
    loop flush ;

: category ( flush straight -- category ) { flush straight -- }
    flush straight 0<> and if 8 exit then
    4 0 count-groups if 7 exit then
    3 0 count-groups 0<> 2 0 count-groups 0<> and if 6 exit then
    flush if 5 exit then
    straight if 4 exit then
    3 0 count-groups if 3 exit then
    2 0 count-groups 2 = if 2 exit then
    2 0 count-groups if 1 exit then
    0 ;

: compose-rank ( flush straight -- score ) { flush straight -- }
    flush straight category 20 lshift
    straight if straight 16 lshift or else 0 0 rank-groups or then ;

: rank-five ( cards -- score ) { cards -- }
    rank-counts 15 erase
    5 0 do
        cards i + c@ 13 mod 2 + rank-counts +
        dup c@ 1+ swap c!
    loop
    cards 1 flush-five 0 rank-mask straight-high compose-rank ;

: collect-five ( cards first second written -- ) { cards first second written -- }
    7 0 do
        i first <> i second <> and if
            cards i + c@ five-cards written + c!
            written 1+ to written
        then
    loop ;

: best-seven ( cards best -- score ) { cards best -- }
    6 0 do
        7 i 1+ do
            cards j i 0 collect-five
            five-cards rank-five best max to best
        loop
    loop best ;

: rank-seven ( cards -- score ) { cards -- }
    cards input-base < cards memory-size 7 - > or if 0 exit then
    0 7 0 do
        cards i + c@ dup 52 >= if 2drop 0 exit then
        1 swap lshift over over and if 2drop 0 exit then
        or
    loop drop
    cards 0 best-seven ;

: next-tier ( count floor ceiling -- cap ) { count floor ceiling -- }
    count 0 do
        contributed i cells + @ dup floor > if ceiling min to ceiling else drop then
    loop ceiling ;

: tier-value ( count floor cap value -- value ) { count floor cap value -- }
    count 0 do
        contributed i cells + @ cap min floor - 0 max value + to value
    loop value ;

: tier-best ( count cap best -- score ) { count cap best -- }
    count 0 do
        contributed i cells + @ cap >= if hand-scores i cells + @ best max to best then
    loop best ;

: tier-winner ( seat cap best -- flag ) { seat cap best -- }
    contributed seat cells + @ cap >= hand-scores seat cells + @ best = and ;

: winner-count ( count cap best winners -- count ) { count cap best winners -- }
    count 0 do i cap best tier-winner if winners 1+ to winners then loop winners ;

: award-at ( seat fraction remainder address -- remainder ) { seat fraction remainder address -- }
    fraction remainder 0> if 1+ then address @ + address !
    remainder 1- 0 max ;

: award-seat ( remainder seat cap best fraction -- remainder ) { remainder seat cap best fraction -- }
    seat cap best tier-winner if
        seat fraction remainder seat cells pot-winnings + award-at
    else remainder then ;

: award-tier ( count button cap best value winners -- ok ) { count button cap best value winners -- }
    winners 0= if 0 exit then
    value winners mod
    count 0 do
        button i 1+ + count mod cap best value winners / award-seat
    loop drop 1 ;

: apply-tier ( count button floor cap best -- ok ) { count button floor cap best -- }
    best 0= if 0 exit then
    count button cap best count floor cap 0 tier-value count cap best 0 winner-count award-tier ;

: distribute-pots ( count button floor cap -- ok ) { count button floor cap -- }
    begin
        count floor money-limit 1+ next-tier to cap
        cap money-limit <=
    while
        count button floor cap count cap 0 tier-best apply-tier 0= if 0 exit then
        cap to floor
    repeat 1 ;

\ Showdown record: board (5), then seat records (18): two hole-card bytes,
\ committed sats (8), uncommitted sats (8). A muck uses ff ff.
: unique-cards ( cards count -- ok ) { cards count -- }
    count 0 do
        cards i + c@ dup 52 >= if drop 0 exit then
        1 swap lshift dup showdown-seen @ and if drop 0 exit then
        showdown-seen @ or showdown-seen !
    loop 1 ;

: load-seat ( board record seat -- ok ) { board record seat -- }
    record 2 + @ dup 0< over money-limit > or if drop 0 exit then
    contributed seat cells + !
    record 10 + @ dup 0< over money-limit > or if drop 0 exit then
    uncommitted seat cells + !
    record c@ 255 = record 1+ c@ 255 = and if
        0 hand-scores seat cells + ! 1 exit
    then
    record 2 unique-cards 0= if 0 exit then
    board showdown-cards 5 move record showdown-cards 5 + 2 move
    showdown-cards 0 best-seven dup 0= if drop 0 exit then
    hand-scores seat cells + ! 1 ;

: write-showdown ( count result -- length ) { count result -- }
    count 0 do
        hand-scores i cells + @ result i 24 * + !
        pot-winnings i cells + @ result i 24 * 8 + + !
        uncommitted i cells + @ result i 24 * 16 + + !
    loop count 24 * ;

: allocate-showdown ( board count button result -- length ) { board count button result -- }
    count 2 < count 9 > or button 0< or button count >= or if 0 exit then
    board input-base < board memory-size count 18 * 5 + - > or
    result board count 18 * 5 + + < or result memory-size count 24 * - > or if 0 exit then
    pot-winnings 72 erase
    0 showdown-seen ! board 5 unique-cards 0= if 0 exit then
    count 0 do
        board board 5 + i 18 * + i load-seat 0= if 0 exit then
    loop
    count button 0 0 distribute-pots 0= if 0 exit then
    count result write-showdown ;

export rank-seven
export allocate-showdown
