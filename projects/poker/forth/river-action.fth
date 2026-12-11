REQUIRE turn-action.fth

\ Turn Check request: outpoints, actual lock length and bytes, River code length and bytes.
: write-turn-check-state ( state target actor -- ) { state target actor -- }
    state target 140 move
    state 132 + c@ 1+ target 132 + c!
    actor 0= if
        2 target 134 + c! 1 target 135 + c!
    else
        actor 1+ poker-seats mod target 135 + c!
    then ;

: turn-check-sized ( request output length -- size ) { request output length | state actor next-code code-size -- }
    length 253 < length 65536 >= or request memory-size request-head - length - 8 - > or if 0 exit then
    request request-head + c@ 76 <> request request-head + 1+ c@ 140 <> or if 0 exit then
    request request-head + 2 + to state
    state 132 + c@ 127 >= state 133 + c@ 2 <> or state 134 + c@ 1 <> or if 0 exit then
    state 135 + c@ to actor
    actor poker-seats >= if 0 exit then
    request request-head + length + to next-code
    next-code @ to code-size
    next-code 8 + to next-code
    actor 0= if
        code-size 111 < code-size 65393 > or if 0 exit then
    else
        code-size 0<> if 0 exit then
        state 140 + to next-code
        length 142 - to code-size
    then
    next-code memory-size code-size - >
    output request request-head + length + 8 + < or
    output next-code code-size + < or
    output memory-size candidate-head - 142 - code-size - > or if 0 exit then
    request output code-size 142 + write-bet-header
    76 output output-lock + c! 140 output output-lock + 1+ c!
    state output output-lock + 2 + actor write-turn-check-state
    next-code output output-lock + 142 + code-size move
    candidate-head 142 + code-size + ;

: check-turn ( request output -- size ) { request output -- }
    request input-base < request memory-size request-head - > or if 0 exit then
    request output request 72 + @ turn-check-sized ;

\ River request uses the Turn layout with one more byte in the prior board state.
284 constant river-bundle-at
: river-code-length-at ( -- offset ) river-bundle-at poker-bundle-size + ;
: river-code-at ( -- offset ) river-code-length-at 8 + ;
324 constant river-lock-code-at

: write-river-state ( state bundle code size target -- ) { state bundle code size target -- }
    76 target c! 141 target 1+ c!
    state target 2 + 132 move
    state 132 + c@ 1+ target 134 + c!
    3 target 135 + c!
    state 44 + @ 10000 = if 2 else 1 then target 136 + c!
    1 target 137 + c!
    state 136 + target 138 + 4 move
    bundle poker-bundle-size 1- + c@ target 142 + c!
    code target 143 + size move ;

: write-river-transaction ( request output size -- size ) { request output size | bundle commitment length -- }
    river-lock-code-at size + output + to commitment
    request river-bundle-at + to bundle
    size 373 + to length
    output length erase
    2 output c! 4 output 4 + c!
    request 1- output 4 receive-shards
    2 output 169 + c!
    poker-stake output 170 + !
    253 output 178 + c! size 143 + output 179 + turn-u16!
    request turn-state-at + bundle request river-code-at + size output 181 + write-river-state
    36 commitment 8 + c! 106 commitment 10 + c! 33 commitment 11 + c!
    bundle poker-bundle-size 1- + c@ commitment 12 + c!
    bundle poker-bundle-size commitment 13 + poker-sha256
    length ;

: reveal-river ( request output -- size ) { request output | state size -- }
    request input-base < request memory-size river-code-at - > or if 0 exit then
    request river-code-length-at + @ to size
    size 110 < size 65393 > or request river-code-at + size + memory-size > or if 0 exit then
    output request river-code-at + size + < output memory-size size - 373 - > or if 0 exit then
    request turn-state-at + to state
    state 132 + c@ 127 >= state 133 + c@ 2 <> or state 134 + c@ 2 <> or if 0 exit then
    request output size write-river-transaction ;

export check-turn
export reveal-river
