REQUIRE sha256-wasm.fth

\ Public header: game outpoint[36], terms[32], deck[32], Flop slot[1],
\ ciphertext[66], six ordered Arkworks share keys[198] and hashOutputs[32].
\ The request then
\ carries the original 1363-byte Forth witness payload (six shares and card).
397 constant reveal-public-header-size
1363 constant reveal-public-bundle-size
1760 constant reveal-public-request-size
430 constant reveal-public-statement-size

: reveal-public-statement ( request output -- length ) { request output -- }
    request input-base < request memory-size reveal-public-request-size - > or
    output request reveal-public-request-size + < or
    output memory-size reveal-public-statement-size - > or if 0 exit then
    request 100 + c@ dup 13 < swap 15 > or if 0 exit then
    request reveal-public-request-size + 1- c@ 52 >= if 0 exit then
    request output reveal-public-header-size move
    request reveal-public-request-size + 1- c@ output reveal-public-header-size + c!
    request reveal-public-header-size + reveal-public-bundle-size
    output reveal-public-header-size + 1+ poker-sha256
    reveal-public-statement-size ;

export reveal-public-statement
