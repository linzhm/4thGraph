REQUIRE reveal-checksig-witness.fth

229 constant reveal-proof-request-size
297 constant reveal-spend-header-size
16384 constant reveal-script-code-limit
create reveal-preimage 16544 allot
create reveal-packet-buffer 2688 allot
create reveal-proof-buffer 227 allot

: reveal-region? ( at length -- flag ) { at length -- }
    at input-base < length 0< or if 0 exit then
    at memory-size <= length memory-size at - <= and ;

: reveal-le-write ( n at width -- ) { n at width -- }
    width 0 do n i 8 * rshift at i + c! loop ;

: reveal-u32@ ( at -- value ) { at -- }
    0 4 0 do at i + c@ i 8 * lshift or loop ;

: reveal-preimage-shape? ( preimage size -- flag ) { preimage size | marker code-length -- }
    preimage size + 4 - reveal-u32@ 65 <> if 0 exit then
    preimage 104 + c@ to marker
    marker 253 < if marker 157 + size = exit then
    marker 253 <> if 0 exit then
    preimage 105 + c@ preimage 106 + c@ 8 lshift or to code-length
    code-length 253 >= code-length reveal-script-code-limit <= and code-length 159 + size = and ;

: reveal-compact-write ( n at -- next ) { n at -- }
    n 253 < if n at c! at 1+ exit then
    n 65536 < if 253 at c! n at 1+ 2 reveal-le-write at 3 + exit then
    254 at c! n at 1+ 4 reveal-le-write at 5 + ;

: reveal-push ( source size dest -- next ) { source size dest | at -- }
    size 76 < if
        size dest c! dest 1+ to at
    else size 256 < if
        76 dest c! size dest 1+ c! dest 2 + to at
    else
        77 dest c! size dest 1+ 2 reveal-le-write dest 3 + to at
    then then
    source at size move at size + ;

: reveal-unlock ( statement proof preimage size output -- length )
    { statement proof preimage size output | at -- }
    statement proof preimage size reveal-packet-buffer reveal-packets 0= if 0 exit then
    preimage size output reveal-push to at
    proof reveal-proof-buffer reveal-encode-proof
    reveal-proof-buffer 227 at reveal-push to at
    3 0 do reveal-packet-buffer i 896 * + 896 at reveal-push to at loop
    at output - ;

\ Request is statement || original proof || ALL|FORKID preimage.
\ Returns scriptSig bytes, or zero if the request or proof is invalid.
: reveal-witness ( request length output capacity -- size ) { request length output capacity | size -- }
    request length reveal-region? 0= output capacity reveal-region? 0= or if 0 exit then
    length reveal-proof-request-size - to size
    size 157 < size reveal-script-code-limit 160 + > or if 0 exit then
    output request length + < capacity size 2930 + < or if 0 exit then
    request reveal-proof-request-size + size reveal-preimage-shape? 0= if 0 exit then
    request request 98 + request reveal-proof-request-size + size output reveal-unlock ;

: reveal-build-preimage ( request script-code code-size output output-size -- size )
    { request script-code code-size output output-size | at -- }
    2 reveal-preimage 4 reveal-le-write
    request 36 reveal-preimage 4 + reveal-hash256
    request 52 + 4 reveal-preimage 36 + reveal-hash256
    request reveal-preimage 68 + 36 move
    code-size reveal-preimage 104 + reveal-compact-write to at
    script-code at code-size move at code-size + to at
    request 36 + at 8 move
    request 52 + at 8 + 4 move
    output output-size at 12 + reveal-hash256
    request 56 + at 44 + 4 move
    65 at 48 + 4 reveal-le-write
    at 52 + reveal-preimage - ;

\ Standalone proof-output spend with one input and one caller-selected output.
\ Request: outpoint[36], previous amount[8], output amount[8], sequence[4],
\ locktime[4], scriptCode length[4], output script length[4], statement[98],
\ original proof[131], scriptCode, output script. Integers use little endian.
\ The client obtains scriptCode from the precompiled lock's executed separator.
: reveal-spend ( request length output capacity -- size )
    { request length output capacity | code-size pay-size code txout txout-size size script-size at -- }
    request length reveal-region? 0= output capacity reveal-region? 0= or if 0 exit then
    length reveal-spend-header-size < output request length + < or if 0 exit then
    request 60 + reveal-u32@ to code-size request 64 + reveal-u32@ to pay-size
    code-size 1 < code-size reveal-script-code-limit > or pay-size 500000 > or if 0 exit then
    length reveal-spend-header-size code-size + pay-size + <> if 0 exit then
    request 36 + @ 0< request 44 + @ 0< or request 44 + @ request 36 + @ > or if 0 exit then
    capacity code-size pay-size + 3180 + < if 0 exit then
    request reveal-spend-header-size + to code
    output capacity + pay-size - 13 - to txout
    request 44 + txout 8 move
    pay-size txout 8 + reveal-compact-write to at
    code code-size + at pay-size move at pay-size + txout - to txout-size
    request code code-size txout txout-size reveal-build-preimage to size
    request 68 + request 166 + reveal-preimage size output 44 + reveal-unlock to script-size
    script-size 0= if 0 exit then
    2 output 4 reveal-le-write 1 output 4 + c! request output 5 + 36 move
    script-size output 41 + reveal-compact-write to at
    at script-size + to at
    request 52 + at 4 move 1 at 4 + c!
    txout at 5 + txout-size move
    request 56 + at 5 + txout-size + 4 move
    53 script-size + txout-size + ;

export reveal-witness
export reveal-spend
