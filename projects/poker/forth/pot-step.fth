REQUIRE showdown.fth

\ Request: settled cap (8), seat count (1), button (1), then per-seat
\ contributed chips (8) and verified rank (8). Rank zero marks ineligibility.
\ Result: new cap, chips dispatched, chips remaining, and kind (8 bytes each),
\ then one award per seat. Kind is 0 for complete, 1 for a pot, 2 for a return.
10 constant pot-step-header
32 constant pot-step-result

: load-pot-seats ( records count total -- ok ) { records count total -- }
    count 0 do
        records i 16 * + @ dup 0< over money-limit > or if drop 0 exit then
        dup contributed i cells + ! total + to total
        records i 16 * + 8 + @ dup 0< over $8e0000 > or if drop 0 exit then
        hand-scores i cells + !
    loop
    total money-limit <= ;

: valid-pot-floor ( count floor found -- ok ) { count floor found -- }
    count 0 do contributed i cells + @ floor = if 1 to found then loop found ;

: tier-funders ( count cap funders -- number ) { count cap funders -- }
    count 0 do contributed i cells + @ cap >= if funders 1+ to funders then loop funders ;

: award-ranked-pot ( count button cap amount best -- ok ) { count button cap amount best -- }
    best 0= if 0 exit then
    count button cap best amount count cap best 0 winner-count award-tier ;

: award-pot-step ( count button cap amount best -- kind ) { count button cap amount best -- }
    count button cap amount best award-ranked-pot 0= if 0 exit then
    count cap 0 tier-funders 1 = if 2 else 1 then ;

: write-pot-step ( count output cap dispatched remaining kind -- length )
    { count output cap dispatched remaining kind -- }
    cap output ! dispatched output 8 + ! remaining output 16 + ! kind output 24 + !
    pot-winnings output pot-step-result + count cells move
    pot-step-result count cells + ;

: emit-pot-step ( count output cap amount kind -- length ) { count output cap amount kind -- }
    kind 0= if 0 exit then
    count output cap amount count cap money-limit 0 tier-value kind write-pot-step ;

: split-next-pot ( count button output floor cap amount -- length ) { count button output floor cap amount -- }
    cap money-limit > if count output floor 0 0 0 write-pot-step exit then
    count output cap amount
    count button cap amount count cap 0 tier-best award-pot-step emit-pot-step ;

: next-pot-at ( count button output floor cap -- length ) { count button output floor cap -- }
    count button output floor cap count floor cap 0 tier-value split-next-pot ;

: pot-step-with-seats ( request output count button -- length ) { request output count button -- }
    count 2 < count 9 > or button count >= or if 0 exit then
    request memory-size pot-step-header - count 16 * - >
    output request pot-step-header + count 16 * + < or
    output memory-size pot-step-result - count cells - > or if 0 exit then
    request pot-step-header + count 0 load-pot-seats 0= if 0 exit then
    count request @ request @ 0= valid-pot-floor 0= if 0 exit then
    pot-winnings 72 erase
    count button output request @ count request @ money-limit 1+ next-tier next-pot-at ;

: settle-pot-step ( request output -- length ) { request output -- }
    request input-base < request memory-size pot-step-header - > or if 0 exit then
    request output request 8 + c@ request 9 + c@ pot-step-with-seats ;

export settle-pot-step
