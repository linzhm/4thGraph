REQUIRE preflop-action.fth

\ Final Call request: the standard preflop request, then template length (8) and bytecode.
101 constant large-output-lock
105 constant large-candidate-head

: write-call-to-flop ( request output state template length -- length ) { request output state template length -- }
    request output length write-bet-header
    254 output 96 + c!
    length 255 and output 97 + c!
    length 8 rshift 255 and output 98 + c!
    length 16 rshift 255 and output 99 + c!
    length 24 rshift output 100 + c!
    0 output length candidate-head + + c!
    0 output length candidate-head + 1+ + c!
    76 output large-output-lock + c! 100 output large-output-lock + 1+ c!
    state output large-output-lock + 2 + 100 move
    template output large-output-lock + 102 + length 102 - move
    state 44 + @ output large-output-lock + 2 + set-next-state
    large-candidate-head length + ;

: call-with-template ( request output state template length -- length ) { request output state template length -- }
    length 65536 <
    template memory-size length 102 - - > or
    output template length 102 - + < or
    output memory-size large-candidate-head - length - > or
    if 0 exit then
    state 32 + c@ 5 <> state 33 + c@ 1 <> or state 34 + c@ 2 <> or if 0 exit then
    request output state template length write-call-to-flop ;

: read-call-to-flop ( request output length -- length ) { request output length -- }
    length 253 < length 65536 >= or request memory-size request-head - 8 - length - > or if 0 exit then
    request request-head + c@ 76 <> request request-head + 1+ c@ 100 <> or if 0 exit then
    request output request request-head + 2 +
    request request-head length + + 8 +
    request request-head length + + @ 102 + call-with-template ;

: call-to-flop ( request output -- length ) { request output -- }
    request input-base < request memory-size request-head - > or if 0 exit then
    request output request 72 + @ read-call-to-flop ;

\ Flop request: outpoints (72), preflop state (100), deck digest (32), cards (3), code length (8), code.
215 constant reveal-head
141 constant flop-state-push

: write-flop ( request output length -- length ) { request output length -- }
    request output length write-bet-header
    76 output output-lock + c! 139 output output-lock + 1+ c!
    request 72 + output 101 + 132 move
    7 output 233 + c! 1 output 234 + c!
    request 116 + @ 10000 = if 2 else 1 then output 235 + c!
    1 output 236 + c!
    request 204 + output 237 + 3 move
    request reveal-head + output 240 + length flop-state-push - move
    candidate-head length + ;

: read-flop ( request output length -- length ) { request output length -- }
    length 253 < length 65536 >= or
    request memory-size reveal-head - length flop-state-push - - > or
    output request reveal-head + length flop-state-push - + < or
    output memory-size candidate-head - length - > or
    if 0 exit then
    request 104 + c@ 6 <> request 105 + c@ 2 <> or request 106 + c@ 1 <> or if 0 exit then
    request output length write-flop ;

: reveal-flop ( request output -- length ) { request output -- }
    request input-base < request memory-size reveal-head - > or if 0 exit then
    request output request 207 + @ flop-state-push + read-flop ;

\ Check uses the actual previous output's flop state and keeps the same locking code.
: write-flop-check ( request output length -- length ) { request output length -- }
    request output length write-bet-header
    request request-head + output output-lock + length move
    output 233 + c@ 1+ output 233 + c!
    output 233 + c@ 13 = if
        2 output 235 + c! 1 output 236 + c!
    else
        output 236 + c@ 1+ poker-seats mod output 236 + c!
    then
    candidate-head length + ;

: read-flop-check ( request output length -- length ) { request output length -- }
    length 253 < length 65536 >= or
    request memory-size request-head - length - > or
    output request request-head + length + < or
    output memory-size candidate-head - length - > or
    if 0 exit then
    request 80 + c@ 76 <> request 81 + c@ 139 <> or
    request 215 + c@ 1 <> or request 216 + c@ 1 <> or if 0 exit then
    request output length write-flop-check ;

: flop-check ( request output -- length ) { request output -- }
    request input-base < request memory-size request-head - > or if 0 exit then
    request output request 72 + @ read-flop-check ;

export call-to-flop
export reveal-flop
export flop-check
