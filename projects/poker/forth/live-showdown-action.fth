REQUIRE river-action.fth
REQUIRE closed-pots.fth

\ River Check takes the existing check request shape with a 141-byte state.
: river-check-sized ( request output length -- size ) { request output length | state actor code bytes target -- }
    length 253 < request memory-size request-head - length - 8 - > or if 0 exit then
    request request-head + c@ 76 <> request request-head + 1+ c@ 141 <> or if 0 exit then
    request request-head + 2 + to state
    state 132 + c@ 127 >= state 133 + c@ 3 <> or state 134 + c@ 1 <> or if 0 exit then
    state 135 + c@ to actor
    actor 6 >= if 0 exit then
    request request-head + length + to code
    code @ to bytes code 8 + to code
    actor 0= if
        bytes 110 < bytes turn-script-limit 143 - >= or if 0 exit then
    else
        bytes 0<> if 0 exit then
        state 141 + to code length 143 - to bytes
    then
    code memory-size bytes - > output code bytes + < or
    output request request-head + length + 8 + < or
    output memory-size candidate-head - 145 - bytes - > or if 0 exit then
    request output bytes 143 + write-bet-header
    output output-lock + to target
    bytes 143 + 65536 >= if
        254 output 96 + c! bytes 143 + output 97 + turn-u32! target 2 + to target
    then
    76 target c! 141 target 1+ c!
    state target 2 + 141 move
    state 132 + c@ 1+ target 134 + c!
    actor 0= if 2 target 136 + c! 1 else actor 1+ 6 mod then target 137 + c!
    code target 143 + bytes move
    target 143 + bytes + 4 erase
    target output - 147 + bytes + ;

: check-river ( request output -- size ) { request output -- }
    request input-base < request memory-size request-head - > or if 0 exit then
    request output request 72 + @ river-check-sized ;

\ River uses the same request and supports the large showdown successor.
: write-final-river ( request output size -- length ) { request output size | bundle target commitment length -- }
    181 size 143 + 65536 >= if 2 + then to target
    output target + to target
    target 143 + size + to commitment
    commitment output - 49 + to length
    request river-bundle-at + to bundle
    output length erase
    2 output c! 4 output 4 + c! request 1- output 4 receive-shards
    2 output 169 + c! 1560000 output 170 + !
    size 143 + 65536 >= if
        254 output 178 + c! size 143 + output 179 + turn-u32!
    else
        253 output 178 + c! size 143 + output 179 + turn-u16!
    then
    request turn-state-at + bundle request river-code-at + size target write-river-state
    36 commitment 8 + c! 106 commitment 10 + c! 33 commitment 11 + c!
    bundle 1362 + c@ commitment 12 + c!
    bundle 1363 commitment 13 + poker-sha256
    length ;

: reveal-final-river ( request output -- length ) { request output | state size -- }
    request input-base < request memory-size river-code-at - > or if 0 exit then
    request river-code-length-at + @ to size
    size 110 < size turn-script-limit 143 - >= or request turn-code-at + size + memory-size > or if 0 exit then
    output request river-code-at + size + < output memory-size size - 375 - > or if 0 exit then
    request turn-state-at + to state
    state 132 + c@ 127 >= state 133 + c@ 2 <> or state 134 + c@ 2 <> or if 0 exit then
    request output size write-final-river ;

\ Proof-funding request: fee and game outpoints, 24 u64 body sizes, followed by the bodies.
264 constant showdown-proof-head

: showdown-proof-length ( request -- length ) { request | total size -- }
    24 0 do
        request 72 + i 8 * + @ to size
        size 65536 < size 37 + turn-script-limit >= or if 0 exit then
        size total + to total
    loop total ;

: write-showdown-proof-funding ( request output bodies -- length ) { request output bodies | source target size length -- }
    bodies 1251 + to length
    output length erase
    2 output c! 1 output 4 + c! request output 5 + 36 move
    4294967295 output 42 + turn-u32! 24 output 46 + c!
    request showdown-proof-head + to source output 47 + to target
    24 0 do
        request 72 + i 8 * + @ to size
        request 36 + source size target write-turn-proof-output
        source size + to source target size 50 + + to target
    loop length ;

: prepare-showdown-proofs ( request output -- length ) { request output | bodies -- }
    request input-base < request memory-size showdown-proof-head - > or if 0 exit then
    request showdown-proof-length to bodies
    bodies 0= request showdown-proof-head + bodies + memory-size > or if 0 exit then
    output request showdown-proof-head + bodies + < output memory-size bodies - 1251 - > or if 0 exit then
    request output bodies write-showdown-proof-funding ;

\ Settlement request: 26 outpoints, river state, 12 hole bytes and 12 bundle digests, six P2PKH scripts.
936 constant showdown-state-at
1077 constant showdown-commitment-at
1473 constant showdown-payees-at
1692 constant showdown-tx-size

: showdown-round-plan ( state scratch -- ok ) { state scratch | wager -- }
    state 44 + @ to wager
    wager 0< wager 10000 > or if 0 exit then
    scratch 153 erase 6 scratch c!
    6 0 do
        state 52 + i 8 * + @ wager <> if 0 exit then
        1 scratch 3 + i 25 * + c!
        wager scratch 4 + i 25 * + !
        260000 wager - scratch 20 + i 25 * + !
    loop
    scratch scratch 160 + close-betting-round closed-plan-size = ;

: write-showdown-commitment ( source target -- ) { source target -- }
    253 target 8 + c! 401 target 9 + turn-u16!
    106 target 12 + c! 77 target 13 + c! 396 target 14 + turn-u16!
    source target 16 + 396 move ;

: write-live-settlement ( request output -- length ) { request output | state scratch cards ranks seat -- }
    request showdown-state-at + to state
    state 133 + c@ 3 <> state 134 + c@ 2 <> or if 0 exit then
    output 2048 + to scratch
    state scratch showdown-round-plan 0= if 0 exit then
    scratch 480 + to cards scratch 512 + to ranks
    state 136 + cards 5 move request showdown-commitment-at + cards 5 + 12 move
    scratch 160 + cards ranks award-closed-pots 0= if 0 exit then
    output showdown-tx-size erase
    2 output c! 26 output 4 + c! request 1- output 26 receive-shards
    7 output 1071 + c!
    6 0 do
        i 1+ 6 mod to seat
        ranks seat 24 * + 8 + @ ranks seat 24 * + 16 + @ +
        request showdown-payees-at + seat 25 * + output 1072 + i 34 * + write-payment
    loop
    request showdown-commitment-at + output 1276 + write-showdown-commitment
    showdown-tx-size ;

: settle-live-showdown ( request output -- length ) { request output -- }
    request input-base < request memory-size showdown-payees-at - 150 - > or if 0 exit then
    output request showdown-payees-at + 150 + < output memory-size 2704 - > or if 0 exit then
    request output write-live-settlement ;

export check-river
export reveal-final-river
export prepare-showdown-proofs
export settle-live-showdown
