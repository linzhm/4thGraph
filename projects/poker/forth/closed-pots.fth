REQUIRE pot-step.fth
REQUIRE settlement-action.fth

\ All snapshot fields are u64 little endian. Header: seat count, button,
\ live mask, pot count. Six seat records: matched, retained, street refund.
\ Six pot records: cumulative cap, amount, eligibility mask. Zero pad unused slots.
320 constant closed-plan-size
176 constant closed-pots-offset
create street-wagers 48 allot

: seat-in-mask ( seat mask -- flag ) { seat mask -- } 1 seat lshift mask and 0<> ;
: chip-amount? ( amount -- flag ) { amount -- } amount 0 >= amount money-limit <= and ;
: closed-seat ( plan seat -- address ) 24 * 32 + + ;
: closed-pot ( plan pot -- address ) 24 * closed-pots-offset + + ;

\ Round-close input: count, button and pending-action mask (one byte each), then seat records
\ of live flag (one byte), previous matched, current street and uncommitted (u64 each).
: read-round-seat ( record seat -- amount ) { record seat | prior street retained -- }
    record c@ 1 > if -1 exit then
    record 1+ @ to prior record 9 + @ to street record 17 + @ to retained
    prior chip-amount? street chip-amount? and retained chip-amount? and 0= if -1 exit then
    prior street + contributed seat cells + !
    street street-wagers seat cells + !
    retained uncommitted seat cells + !
    prior street + retained + ;

: close-read-seats ( request count plan -- ok ) { request count plan | sum value live -- }
    count 0 do
        request 3 + i 25 * + i read-round-seat to value
        value 0< if 0 exit then
        sum value + to sum
        request 3 + i 25 * + c@ i lshift live or to live
    loop
    live plan 16 + !
    live 0<> sum money-limit <= and ;

: close-refund-top ( count plan -- ok ) { count plan | top next seat wager excess -- }
    count 0 do
        street-wagers i cells + @ to wager
        wager top > if
            top to next wager to top i to seat
        else
            next wager max to next
        then
    loop
    top next - to excess
    excess if
        seat plan 16 + @ seat-in-mask 0= if 0 exit then
        contributed seat cells + dup @ excess - swap !
        uncommitted seat cells + dup @ excess + swap !
        excess plan seat closed-seat 16 + !
        next street-wagers seat cells + !
    then
    count 0 do
        i plan 16 + @ seat-in-mask uncommitted i cells + @ 0> and
        street-wagers i cells + @ next < and if 0 exit then
    loop 1 ;

: freeze-pot-mask ( count cap live -- mask ) { count cap live | mask -- }
    count 0 do
        contributed i cells + @ cap >= i live seat-in-mask and if mask 1 i lshift or to mask then
    loop mask ;

: freeze-pot-tiers ( plan count -- ok ) { plan count | floor cap mask pots address -- }
    begin
        count floor money-limit 1+ next-tier to cap cap money-limit <=
    while
        count cap plan 16 + @ freeze-pot-mask to mask
        mask 0= count cap 0 tier-funders 2 < or if 0 exit then
        plan pots closed-pot to address
        cap address ! count floor cap 0 tier-value address 8 + ! mask address 16 + !
        pots 1+ to pots cap to floor
    repeat
    pots plan 24 + ! 1 ;

: close-round-record ( request output count -- length ) { request output count -- }
    count 2 < count 6 > or request 1+ c@ count >= or request 2 + c@ 0<> or if 0 exit then
    request memory-size 3 - count 25 * - > output request 3 + count 25 * + < or
    output memory-size closed-plan-size - > or if 0 exit then
    output closed-plan-size erase
    count output ! request 1+ c@ output 8 + !
    request count output close-read-seats 0= if 0 exit then
    count output close-refund-top 0= if 0 exit then
    count 0 do
        contributed i cells + @ output i closed-seat !
        uncommitted i cells + @ output i closed-seat 8 + !
    loop
    output count freeze-pot-tiers if closed-plan-size else 0 then ;

: close-betting-round ( request output -- length ) { request output -- }
    request input-base < request memory-size 3 - > or if 0 exit then
    request output request c@ close-round-record ;

: rank-closed-seat ( cards seat live -- ok ) { cards seat live | hole -- }
    cards 5 + seat 2 * + to hole
    seat live seat-in-mask if
        hole 2 unique-cards 0= if 0 exit then
        cards showdown-cards 5 move hole showdown-cards 5 + 2 move
        showdown-cards 0 best-seven hand-scores seat cells + !
    else
        hole c@ 255 <> hole 1+ c@ 255 <> or if 0 exit then
        0 hand-scores seat cells + !
    then 1 ;

: award-closed-pot ( plan count pot -- ok ) { plan count pot | amount mask -- }
    pot 8 + @ to amount pot 16 + @ to mask
    amount chip-amount? 0= amount 0= or mask 0= or
    mask plan 16 + @ and mask <> or if 0 exit then
    \ The frozen eligibility mask supplies the cohort to the shared one-pot award.
    count 0 do i mask seat-in-mask 1 and contributed i cells + ! loop
    count plan 8 + @ 1 amount count 1 0 tier-best award-ranked-pot ;

: award-closed-record ( plan cards result count -- length ) { plan cards result count | matched paid retained -- }
    count 2 < count 6 > or
    plan 8 + @ dup 0< swap count >= or or
    plan 16 + @ dup 1 < swap 1 count lshift >= or or
    plan 24 + @ dup 0< swap count > or or if 0 exit then
    cards input-base < cards memory-size 5 - count 2 * - > or
    result cards 5 + count 2 * + < or result plan closed-plan-size + < or
    result memory-size count 24 * - > or if 0 exit then
    0 showdown-seen ! cards 5 unique-cards 0= if 0 exit then
    pot-winnings 72 erase
    count 0 do
        cards i plan 16 + @ rank-closed-seat 0= if 0 exit then
        plan i closed-seat @ dup chip-amount? 0= if drop 0 exit then matched + to matched
        plan i closed-seat 8 + @ dup chip-amount? 0= if drop 0 exit then
        dup uncommitted i cells + ! retained + to retained
    loop
    plan 24 + @ 0 do
        plan i closed-pot 8 + @ paid + to paid
        plan count plan i closed-pot award-closed-pot 0= if 0 exit then
    loop
    paid matched <> matched retained + money-limit > or if 0 exit then
    count result write-showdown ;

: award-closed-pots ( plan cards result -- length ) { plan cards result -- }
    plan input-base < plan memory-size closed-plan-size - > or if 0 exit then
    plan cards result plan @ award-closed-record ;

\ Settlement: two outpoints (72), the approved plan, cards, then P2PKH scripts.
: pay-closed-record ( request output count -- length ) { request output count | cards scripts -- }
    count 2 < count 6 > or if 0 exit then
    request 72 + closed-plan-size + to cards
    cards 5 + count 2 * + to scripts
    scripts memory-size count 25 * - > output scripts count 25 * + < or
    output memory-size 512 - count 24 * - > or if 0 exit then
    request 72 + cards output 512 + award-closed-pots 0= if 0 exit then
    request output count output 512 + scripts 0 pay-showdown ;

: settle-closed-pots ( request output -- length ) { request output -- }
    request input-base < request memory-size 72 - closed-plan-size - > or if 0 exit then
    request output request 72 + @ pay-closed-record ;

export close-betting-round
export award-closed-pots
export settle-closed-pots
