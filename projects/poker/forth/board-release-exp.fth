REQUIRE poker-seats-action.fth

\ Offline client release gate for the existing funded #405 layout.
\ The local observer supplies the current accepted game output, never peer bytes.
\ Cache: hand[32], deck[32], seat[1], witnesses[5][227], ordered by 13,14,15,17,19.
\ Request: slot[1], state length[1], wanted outpoint[36], current outpoint[36],
\          authenticated deck[32], game state[140] (zero-padded).
\ Result: outpoint[36], seat[1], slot[1], that seat's witness[227].
227 constant board-share-size
1200 constant board-cache-size
246 constant board-release-size
265 constant board-packet-size

: board-bytes-equal ( a b length -- flag ) { a b length -- }
    0 length 0 do a i + c@ b i + c@ xor or loop 0= ;

: board-slot-index ( slot -- index )
    poker-hole-count 1+ -
    dup 0 >= over 2 <= and if exit then
    dup 4 = if drop 3 exit then
    6 = if 4 else -1 then ;

: board-waiting ( state length index -- flag ) { state length index -- }
    index 3 < if
        length 100 = state 33 + c@ 2 = and
    else
        length index 136 + = state 133 + c@ index 2 - = and
        state 134 + c@ 2 = and
    then ;

: emit-cached-board-share ( cache request output -- length ) { cache request output | index state length -- }
    cache input-base < cache memory-size board-cache-size - > or
    request cache board-cache-size + < request memory-size board-release-size - > or or
    output request board-release-size + < output memory-size board-packet-size - > or or
    if 0 exit then
    output board-packet-size erase

    request c@ board-slot-index to index
    index 0 < cache 64 + c@ poker-seats >= or if 0 exit then
    request 1+ c@ to length
    request 106 + to state
    state length index board-waiting 0= if 0 exit then

    request 2 + request 38 + 36 board-bytes-equal 0= if 0 exit then
    0 4 0 do request 70 + i + c@ or loop if 0 exit then
    0 32 0 do request 38 + i + c@ or loop 0= if 0 exit then

    cache state 32 board-bytes-equal 0= if 0 exit then
    cache 32 + request 74 + 32 board-bytes-equal 0= if 0 exit then
    index 3 >= if cache 32 + state 100 + 32 board-bytes-equal 0= if 0 exit then then

    request 38 + output 36 move
    cache 64 + c@ output 36 + c!
    request c@ output 37 + c!
    cache 65 + index board-share-size * + output 38 + board-share-size move
    board-packet-size ;

export emit-cached-board-share
