REQUIRE rebet-action.fth

\ Independent proof funding input, exact waiting-game outpoint, two code lengths, two bodies.
88 constant turn-proof-head
500000 constant turn-script-limit

: turn-u16! ( value target -- ) { value target -- }
    value 255 and target c! value 8 rshift 255 and target 1+ c! ;

: turn-u32! ( value target -- ) { value target -- }
    value target turn-u16! value 16 rshift target 2 + turn-u16! ;

: turn-proof-body? ( size -- ok )
    dup 253 37 - >= swap turn-script-limit 37 - < and ;

: turn-proof-output-size ( body -- size )
    dup 37 + 65536 < if 48 else 50 then + ;

: write-turn-proof-output ( waiting code size target -- next ) { waiting code size target | script -- }
    1000 target !
    size 37 + 65536 < if
        253 target 8 + c! size 37 + target 9 + turn-u16!
        target 11 + to script
    else
        254 target 8 + c! size 37 + target 9 + turn-u32!
        target 13 + to script
    then
    36 script c! waiting script 1+ 36 move
    code script 37 + size move
    script 37 + size + ;

: prepare-turn-sized ( request output first second -- size ) { request output first second | length target -- }
    first turn-proof-body? second turn-proof-body? and 0= if 0 exit then
    request turn-proof-head + first + second + memory-size > if 0 exit then
    output request turn-proof-head + first + second + < if 0 exit then
    first turn-proof-output-size second turn-proof-output-size + 51 + to length
    output memory-size length - > if 0 exit then
    output length erase
    2 output c! 1 output 4 + c!
    request output 5 + 36 move
    4294967295 output 42 + turn-u32! 2 output 46 + c!
    request 36 + request turn-proof-head + first output 47 + write-turn-proof-output to target
    request 36 + request turn-proof-head + first + second target write-turn-proof-output drop
    length ;

: prepare-turn-proofs ( request output -- size ) { request output -- }
    request input-base < request memory-size turn-proof-head - > or if 0 exit then
    request output request 72 + @ request 80 + @ prepare-turn-sized ;

\ Turn request: 4 outpoints (144), flop state (139), bundle for the active table, handoff length (8), code.
144 constant turn-state-at
283 constant turn-bundle-at
: turn-code-length-at ( -- offset ) turn-bundle-at poker-bundle-size + ;
: turn-code-at ( -- offset ) turn-code-length-at 8 + ;
323 constant turn-lock-code-at

: write-turn-state ( state bundle code size target -- ) { state bundle code size target -- }
    76 target c! 140 target 1+ c!
    state target 2 + 132 move
    state 132 + c@ 1+ target 134 + c!
    2 target 135 + c!
    state 44 + @ 10000 = if 2 else 1 then target 136 + c!
    1 target 137 + c!
    state 136 + target 138 + 3 move
    bundle poker-bundle-size 1- + c@ target 141 + c!
    code target 142 + size move ;

: write-turn-transaction ( request output size -- size ) { request output size | bundle commitment length -- }
    turn-lock-code-at size + output + to commitment
    request turn-bundle-at + to bundle
    size 372 + to length
    output length erase
    2 output c! 4 output 4 + c!
    request 1- output 4 receive-shards
    2 output 169 + c!
    poker-stake output 170 + !
    253 output 178 + c! size 142 + output 179 + turn-u16!
    request turn-state-at + bundle request turn-code-at + size output 181 + write-turn-state
    36 commitment 8 + c! 106 commitment 10 + c! 33 commitment 11 + c!
    bundle poker-bundle-size 1- + c@ commitment 12 + c!
    bundle poker-bundle-size commitment 13 + poker-sha256
    length ;

: reveal-turn ( request output -- size ) { request output | state size -- }
    request input-base < request memory-size turn-code-at - > or if 0 exit then
    request turn-code-length-at + @ to size
    size 111 < size 65394 > or request turn-code-at + size + memory-size > or if 0 exit then
    output request turn-code-at + size + < output memory-size size - 372 - > or if 0 exit then
    request turn-state-at + to state
    state 132 + c@ 127 >= state 133 + c@ 1 <> or state 134 + c@ 2 <> or if 0 exit then
    request output size write-turn-transaction ;

export prepare-turn-proofs
export reveal-turn
