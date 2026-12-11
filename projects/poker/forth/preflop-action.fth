REQUIRE poker-seats-action.fth

\ Request: game and fee outpoints (72), lock length (8), actual lock bytes.
\ Output: canonical unsigned BSV candidate spending both outpoints.
80 constant request-head
88 constant output-start
99 constant output-lock
103 constant candidate-head

: write-bet-header ( request output length -- ) { request output length -- }
    output candidate-head length + erase
    2 output c! 2 output 4 + c!
    request output 5 + 36 move
    254 output 42 + c!
    255 output 43 + c! 255 output 44 + c! 255 output 45 + c!
    request 36 + output 46 + 36 move
    255 output 83 + c! 255 output 84 + c!
    255 output 85 + c! 255 output 86 + c!
    1 output 87 + c!
    poker-stake output output-start + !
    253 output 96 + c!
    length 255 and output 97 + c!
    length 8 rshift output 98 + c! ;

: set-next-state ( price state -- ) { price state -- }
    state 34 + c@ 8 * state 52 + + price swap !
    price state 44 + !
    state 32 + c@ 1+ state 32 + c!
    state 32 + c@ 6 = if
        2 state 33 + c! 1 state 34 + c!
    else
        1 state 33 + c! state 34 + c@ 1+ poker-seats mod state 34 + c!
    then
    3 state 35 + c! ;

: write-bet ( total request output length state -- length ) { total request output length state -- }
    request output length write-bet-header
    request request-head + output output-lock + length move
    state 33 + c@ 0 = if total 2000 - output output-lock + 38 + ! then
    total output output-lock + 2 + set-next-state
    candidate-head length + ;

: choose-bet ( total phase request output length state -- length ) { total phase request output length state -- }
    state 33 + c@ phase <> state 34 + c@ poker-seats >= or if 0 exit then
    phase 0 = if
        total 4000 < total 10000 > or if 0 exit then
    else
        state 44 + @ to total
        total state 34 + c@ 8 * state 52 + + @ <= if 0 exit then
    then
    total request output length state write-bet ;

: check-buffer ( total phase request output length -- length ) { total phase request output length -- }
    length 253 < length 65536 >= or
    request memory-size request-head - length - > or
    output request request-head + length + < or
    output memory-size candidate-head - length - > or
    if 0 exit then
    request request-head + c@ 76 <> request request-head + 1+ c@ 100 <> or if 0 exit then
    total phase request output length request request-head + 2 + choose-bet ;

: build-bet ( total phase request output -- length ) { total phase request output -- }
    request input-base < request memory-size request-head - > or if 0 exit then
    total phase request output request 72 + @ check-buffer ;

: raise-to ( total request output -- length ) { total request output -- } total 0 request output build-bet ;
: call ( request output -- length ) { request output -- } 0 1 request output build-bet ;
export raise-to
export call
