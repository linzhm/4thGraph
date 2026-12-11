REQUIRE preflop-action.fth

\ The request has game and sponsor outpoints, then the length and actual lock.
: river-check-candidate ( request output -- length ) { request output | length state actor next -- }
    request input-base < request memory-size request-head - > or if 0 exit then
    request 72 + @ to length
    length 253 < length 65536 >= or
    request memory-size request-head - length - > or
    output request request-head + length + < or
    output memory-size candidate-head - length - > or if 0 exit then
    request request-head + c@ 76 <> request request-head + 1+ c@ 141 <> or if 0 exit then
    request request-head + 2 + to state
    state 133 + c@ 3 <> state 134 + c@ 1 <> or state 132 + c@ 127 >= or if 0 exit then
    state 135 + c@ to actor
    actor 6 >= if 0 exit then
    request output length write-bet-header
    request request-head + output output-lock + length move
    output output-lock + 2 + to next
    state 132 + c@ 1+ next 132 + c!
    actor 0= if
        3 next 134 + c! 255 next 135 + c!
    else
        actor 1+ 6 mod next 135 + c!
    then
    candidate-head length + ;

export river-check-candidate
