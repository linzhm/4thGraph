REQUIRE settlement-action.fth
REQUIRE sha256-wasm.fth

\ Cash adapter. The generic allocator returns per-seat chip balances.
\ A cash settlement maps those balances to payments using the supplied scripts.
\ The showdown request supplies two outpoints, stake, hand id, board, three
\ 34-byte openings, then the settlement code length and bytes.
227 constant cash-request-head
44 constant cash-settlement-prefix
500000 constant cash-script-limit

: hold-em-hole-commitment ( request digest -- ok ) { request digest -- }
    request input-base < request memory-size 67 - > or
    digest request 67 + < or digest memory-size 32 - > or
    if 0 exit then
    request 32 + c@ 9 >= if 0 exit then
    0 showdown-seen !
    request 33 + 2 unique-cards 0= if 0 exit then
    request 67 digest poker-sha256 1 ;

: cash-check-cards ( request -- ok ) { request -- }
    0 showdown-seen ! request 112 + 5 unique-cards 0= if 0 exit then
    3 0 do request 117 + i 34 * + 2 unique-cards 0= if 0 exit then loop
    1 ;

: write-cash-header ( request output length extra -- ) { request output length extra -- }
    request output length extra + write-bet-header
    request 72 + @ output output-start + !
    extra if
        254 output 96 + c!
        length 255 and output 97 + c!
        length 8 rshift 255 and output 98 + c!
        length 16 rshift output 99 + c!
        length 24 rshift output 100 + c!
    then ;

: build-cash-showdown ( request output size extra prefix -- length ) { request output size extra prefix -- }
    request output size cash-settlement-prefix + extra write-cash-header
    43 prefix c!
    request 80 + prefix 1+ 37 move
    3 0 do request 117 + i 34 * + prefix 38 + i 2 * + 2 move loop
    request cash-request-head + prefix cash-settlement-prefix + size move
    candidate-head extra + cash-settlement-prefix + size + ;

: place-cash-showdown ( request output size extra -- length ) { request output size extra -- }
    request output size extra output 99 + extra + build-cash-showdown ;

: cash-showdown-sized ( request output size -- length ) { request output size -- }
    size 253 < size cash-script-limit cash-settlement-prefix - > or
    request memory-size cash-request-head - size - > or
    output request cash-request-head + size + < or
    output memory-size candidate-head cash-settlement-prefix + 2 + - size - > or
    if 0 exit then
    request cash-check-cards 0= if 0 exit then
    request output size size cash-settlement-prefix + 65536 >= if 2 else 0 then place-cash-showdown ;

: cash-showdown-candidate ( request output -- length ) { request output -- }
    request input-base < request memory-size cash-request-head - > or if 0 exit then
    request 72 + @ dup 1 < swap money-limit > or if 0 exit then
    request output request 219 + @ cash-showdown-sized ;

export hold-em-hole-commitment
export cash-showdown-candidate
