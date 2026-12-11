REQUIRE sibling-flop-action.fth

8 constant reveal-inputs
289 constant reveal-state     \ Input count and eight outpoints in the request.
602 constant reveal-fixed-tx  \ Eight unsigned inputs, output headers and fixed payloads.
479 constant reveal-sequence  \ Flop sequence offset in the unsigned transaction.

: full-bet? ( total state -- ok ) { total state | price extra -- }
    state 44 + @ to price total price - to extra
    state 33 + c@ 2 >= state 34 + c@ poker-seats >= or state 32 + c@ 119 >= or if 0 exit then
    total 10000 > total state 34 + c@ 8 * state 52 + + @ <= or if 0 exit then
    extra 0= if state 33 + c@ 1 = else extra state 36 + @ >= then ;

: closes-preflop? ( total state -- ok ) { total state -- }
    total state 44 + @ = state 34 + c@ 1+ poker-seats mod state 35 + c@ = and ;

: write-rebet-state ( total state target -- ) { total state target | actor next -- }
    state 34 + c@ to actor
    actor 1+ poker-seats mod to next
    state target 100 move
    total target 52 + actor 8 * + !
    total state 44 + @ > if
        total state 44 + @ - target 36 + !
        actor target 35 + c!
    then
    total target 44 + !
    state 32 + c@ 1+ target 32 + c!
    total state closes-preflop? if
        2 target 33 + c! 1 target 34 + c!
    else
        1 target 33 + c! next target 34 + c!
    then ;

: write-ordinary-rebet ( total request output length -- size ) { total request output length | state -- }
    request request-head + 2 + to state
    total state full-bet? 0= total state closes-preflop? or if 0 exit then
    request output length write-bet-header
    request request-head + output output-lock + length move
    total state output output-lock + 2 + write-rebet-state
    candidate-head length + ;

: rebet-with-length ( total request output length -- size ) { total request output length -- }
    length 253 < length 65536 >= or
    request memory-size request-head - length - > or
    output request request-head + length + < or
    output memory-size candidate-head - length - > or if 0 exit then
    request request-head + c@ 76 <> request request-head + 1+ c@ 100 <> or
    request request-head + 102 + c@ 171 <> or if 0 exit then
    total request output length write-ordinary-rebet ;

: ordinary-rebet ( total request output -- size ) { total request output -- }
    request input-base < request memory-size request-head - > or if 0 exit then
    total request output request 72 + @ rebet-with-length ;

: write-rebet-close ( request output atom-size description-size serialized doublings -- size )
    { request output atom-size description-size serialized doublings -- }
    request output 0 write-bet-header
    7 output 87 + c!
    request call-prepare-head + atom-size request call-prepare-head + atom-size +
    request call-prepare-head + atom-size + description-size +
    output output-start + output output-start + serialized +
    doublings call-expand-outputs 0= if 0 exit then
    request 116 + @ request 72 + output 101 + write-rebet-state
    output output-start + serialized + 4 erase
    output-start serialized + 4 + ;

: rebet-close-sized ( request output atom-size description-size doublings -- size )
    { request output atom-size description-size doublings | serialized -- }
    atom-size 1 < atom-size 500 > or description-size call-prepare-literals 4 * < or description-size 500000 > or if 0 exit then
    request call-prepare-head + atom-size + description-size + memory-size >
    output request call-prepare-head + atom-size + description-size + < or if 0 exit then
    description-size call-prepare-literals 4 * - atom-size call-prepare-literals 1- * doublings lshift + to serialized
    serialized 113 < output output-start + serialized + 4 + memory-size > or if 0 exit then
    request output atom-size description-size serialized doublings write-rebet-close ;

: close-rebet-with-repetitions ( request output doublings -- size ) { request output doublings -- }
    request input-base < request memory-size call-prepare-head - > or if 0 exit then
    request 116 + @ request 72 + full-bet? 0=
    request 116 + @ request 72 + closes-preflop? 0= or if 0 exit then
    request output request 172 + @ request 180 + @ doublings rebet-close-sized ;

: close-rebet ( request output -- size ) 8 close-rebet-with-repetitions ;
: close-rebet-paired ( request output -- size ) 7 close-rebet-with-repetitions ;

: write-rebet-flop ( request output state length -- size ) { request output state length -- }
    length 112 < length 65395 >= or
    state memory-size proof-code-start - length - > or
    output state proof-code-start + length + < or
    output memory-size reveal-fixed-tx - length - > or if 0 exit then
    state 33 + c@ 2 <> state 34 + c@ 1 <> or if 0 exit then
    request output reveal-inputs state length build-sharded-flop
    state 32 + c@ 1+ output reveal-sequence + c! ;

: reveal-rebet-flop ( request output -- size ) { request output | state -- }
    request input-base < request memory-size proof-code-start reveal-state + - > or if 0 exit then
    request c@ reveal-inputs <> if 0 exit then
    request reveal-state + to state
    request output state state proof-code-length + @ write-rebet-flop ;

: check-rebet-flop ( request output -- size ) { request output | size -- }
    request output flop-check to size
    size if
        output 233 + c@ output 133 + c@ poker-seats 1+ + = if
            2 output 235 + c! 1 output 236 + c!
        else
            1 output 235 + c! request 217 + c@ 1+ poker-seats mod output 236 + c!
        then
    then size ;

export ordinary-rebet
export close-rebet
export reveal-rebet-flop
export check-rebet-flop
