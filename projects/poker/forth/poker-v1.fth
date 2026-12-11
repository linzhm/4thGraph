REQUIRE live-showdown-action.fth
REQUIRE board-release-exp.fth
REQUIRE reveal-checksig-witness.fth

: poker-contract-id ( -- id ) 1347373906 ;  \ ASCII POKR as a big-endian integer.
: poker-version ( -- version ) 1 ;

\ Return the action mask and the full-raise bounds for an observed v1 state.
\ Bits: Call, RaiseTo, Check, RevealBoard, Settle, closes round, all-in.
: poker-preflop-actions ( state limit -- mask ) { state limit | price minimum mask -- }
    state 44 + @ to price
    price state 36 + @ + to minimum
    price state full-bet? 1 and to mask
    mask price state closes-preflop? 32 and or to mask
    minimum price > minimum state full-bet? and if
        minimum limit ! 10000 limit 8 + !
        mask 2 or to mask
    then mask ;

: poker-actions ( state length bounds -- mask ) { state length bounds -- }
    length 100 <> length 139 < length 141 > or and if 0 exit then
    state input-base < state memory-size length - > or
    bounds state length + < or bounds memory-size 16 - > or if 0 exit then
    bounds 16 erase
    length 100 = if
        state 33 + c@ 2 = if
            8 state 44 + @ 10000 = 64 and or exit
        then
        state bounds poker-preflop-actions exit
    then
    state 133 + c@ length 138 - <> if 0 exit then
    state 134 + c@ 2 = if
        length 141 = if 16 else 8 then state 44 + @ 10000 = 64 and or exit
    then
    state 134 + c@ 1 = state 135 + c@ poker-seats < and state 132 + c@ 127 < and
    if 4 state 135 + c@ 0= 32 and or else 0 then ;

\ The request encodes the public ciphertext, six contexts and keys in seat
\ order, six original proofs, and the verified 52-card encoding table.
66 constant poker-open-contexts
258 constant poker-open-keys
456 constant poker-open-proofs
1242 constant poker-open-cards
2958 constant poker-open-size
create poker-open-point 64 allot
create poker-open-statement 98 allot

: poker-open-card-id ( cards -- card ) { cards | sign -- }
    poker-open-point rw-point-infinity? if -1 exit then
    rw-field-half poker-open-point 32 + rw-less? 128 and to sign
    52 0 do
        cards i 33 * + poker-open-point 32 board-bytes-equal
        cards i 33 * + 32 + c@ sign = and if i exit then
    loop -1 ;

: poker-open-shares ( request output -- card ) { request output | proof lane -- }
    request 33 + poker-open-point rw-decode-arkworks 0= if -1 exit then
    request poker-open-statement 65 + 33 move
    poker-seats 0 do
        request poker-open-contexts + i 32 * + poker-open-statement 32 move
        request poker-open-keys + i 33 * + poker-open-statement 32 + 33 move
        request poker-open-proofs + i 131 * + to proof
        poker-open-statement proof reveal-proof-relation? 0= if -1 exit then
        output i 227 * + to lane
        proof lane reveal-encode-proof
        reveal-token-point reveal-token-point rw-point-negate
        poker-open-point reveal-token-point poker-open-point rw-point-add
    loop
    request poker-open-cards + poker-open-card-id ;

: poker-open ( request output -- size ) { request output | card -- }
    request input-base < request memory-size poker-open-size - > or
    output request poker-open-size + < or
    output memory-size poker-bundle-size - > or if 0 exit then
    request output poker-open-shares to card
    card 0< if output poker-bundle-size erase 0 exit then
    card output poker-bundle-size 1- + c!
    poker-bundle-size ;

: poker-wager ( request output -- size ) { request output -- }
    request input-base < request memory-size 8 - > or if 0 exit then
    request @ request 8 + output ordinary-rebet ;

\ Button zero. At heads-up the button posts the small blind and acts first preflop.
: poker-initial ( hand output -- size ) { hand output | small big -- }
    hand input-base < hand memory-size 32 - > or
    output hand 32 + < or output memory-size 100 - > or if 0 exit then
    output 100 erase hand output 32 move
    poker-seats 2 = if 0 else 1 then to small
    small 1+ to big
    big 1+ poker-seats mod output 34 + c!
    255 output 35 + c! 2000 output 36 + ! 2000 output 44 + !
    1000 output 52 + small 8 * + ! 2000 output 52 + big 8 * + !
    100 ;

export poker-configure
export poker-initial
export poker-wager
export poker-contract-id
export poker-version
export poker-actions
export poker-open
