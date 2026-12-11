REQUIRE showdown.fth
REQUIRE preflop-action.fth

\ Request: two outpoints (72), seat count/button (2), flop/turn/river (5),
\ then showdown records (18 per seat) and payout locking scripts (25 per seat).
: write-payment ( amount script output -- ) { amount script output -- }
    amount output ! 25 output 8 + c!
    script output 9 + 25 move ;

: pay-showdown ( request output count results scripts payments -- length ) { request output count results scripts payments -- }
    request output 0 write-bet-header
    count 0 do
        results i 24 * + 8 + @ results i 24 * + 16 + @ + dup if
            scripts i 25 * + output 88 + payments 34 * + write-payment
            payments 1+ to payments
        else drop then
    loop
    payments 0= if 0 exit then
    payments output 87 + c!
    output 88 + payments 34 * + 4 erase
    payments 34 * 92 + ;

: rate-and-pay ( request output count results -- length ) { request output count results -- }
    request 74 + count request 73 + c@ results allocate-showdown 0= if 0 exit then
    request output count results request 79 + count 18 * + 0 pay-showdown ;

: build-settlement ( request output count -- length ) { request output count -- }
    count 2 < count 9 > or if 0 exit then
    request memory-size 79 - count 43 * - >
    output request 79 + count 43 * + < or
    output memory-size 512 - count 24 * - > or
    if 0 exit then
    request output count output 512 + rate-and-pay ;

: settle-showdown ( request output -- length ) { request output -- }
    request input-base < request memory-size 74 - > or if 0 exit then
    request output request 72 + c@ build-settlement ;

export settle-showdown
