REQUIRE funded-flop-action.fth
REQUIRE sha256-wasm.fth

\ Request: input count, ordered outpoints, state (100), deck (32), cards (3),
\ three proof bundles (1363 each), the next lock code's length (8) and the code.
: proof-code-length ( -- offset ) 135 poker-bundle-size 3 * + ;
: proof-code-start ( -- offset ) proof-code-length 8 + ;
: receive-shards ( request target count -- ) { request target count -- }
    count 0 do
        request 1+ i 36 * + target 5 + i 41 * + 36 move
        255 target 42 + i 41 * + c!
        255 target 43 + i 41 * + c!
        255 target 44 + i 41 * + c!
        255 target 45 + i 41 * + c!
    loop
    254 target 42 + c! ;

: write-flop-state ( state lock code-length -- ) { state lock code-length -- }
    76 lock c! 139 lock 1+ c!
    state lock 2 + 132 move
    7 lock 134 + c! 1 lock 135 + c!
    state 44 + @ 10000 = if 2 else 1 then lock 136 + c!
    1 lock 137 + c!
    state 132 + lock 138 + 3 move
    state proof-code-start + lock 141 + code-length move ;

: write-flop-commitments ( state output -- ) { state output -- }
    103 output 8 + c!
    106 output 10 + c! 76 output 11 + c! 99 output 12 + c!
    state 132 + output 13 + 3 move
    3 0 do state 135 + i poker-bundle-size * + poker-bundle-size output 16 + i 32 * + poker-sha256 loop ;

: build-sharded-flop ( request output count state length -- length ) { request output count state length -- }
    output count 41 * 274 + length + erase
    2 output c! count output 4 + c!
    request output count receive-shards
    2 output 5 + count 41 * + c!
    poker-stake output 6 + count 41 * + !
    253 output 14 + count 41 * + c!
    length 141 + 255 and output 15 + count 41 * + c!
    length 141 + 8 rshift output 16 + count 41 * + c!
    state output 17 + count 41 * + length write-flop-state
    state output 158 + count 41 * + length + write-flop-commitments
    count 41 * 274 + length + ;

: sharded-flop-checked ( request output count state length -- length ) { request output count state length -- }
    length 112 < length 65395 >= or
    state memory-size proof-code-start - length - > or
    output state proof-code-start + length + < or
    output memory-size count 41 * 274 + - length - > or
    if 0 exit then
    state 32 + c@ 6 <> state 33 + c@ 2 <> or state 34 + c@ 1 <> or if 0 exit then
    request output count state length build-sharded-flop ;

: sharded-flop-count ( request output count -- length ) { request output count -- }
    count 5 < count 20 > or if 0 exit then
    request memory-size count 36 * proof-code-start 1+ + - > if 0 exit then
    request output count request count 36 * 1+ + request count 36 * proof-code-length 1+ + + @ sharded-flop-checked ;

: sharded-flop ( request output -- length ) { request output -- }
    request input-base < request memory-size >= or if 0 exit then
    request output request c@ sharded-flop-count ;

export sharded-flop
