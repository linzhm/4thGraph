REQUIRE rebet-action.fth
REQUIRE reveal-checksig-action.fth

54 constant checksig-close-runs
34 constant checksig-mixed-close-runs
6 constant checksig-flop-shares
3 constant checksig-lane-shares
2688 constant checksig-share-packet-size
787 constant checksig-raw-bundle-size
1363 constant checksig-bundle-size

: checksig-expand-outputs ( cursor end atom atom-size target limit runs copies -- ok )
    { cursor end atom atom-size target limit runs copies | width run-size -- }
    atom-size copies * to run-size
    runs 1+ 0 do
        cursor end 4 - > if 0 exit then
        cursor reveal-u32@ to width
        cursor 4 + to cursor
        width end cursor - > width limit target - > or if 0 exit then
        cursor target width move
        cursor width + to cursor target width + to target
        i runs < if
            run-size limit target - > if 0 exit then
            copies 1 = if atom target atom-size move else atom atom-size target call-copy-run then
            target run-size + to target
        then
    loop
    cursor end = target limit = and ;

\ Use the normal rebet request with zero separate atom bytes. The committed
\ description carries its atom, followed by the length-prefixed fragments.
: close-checksig-description ( request length output capacity runs copies -- size )
    { request length output capacity runs copies | start size atom-size serialized fragments end -- }
    length call-prepare-head < request length reveal-region? 0= or
    output capacity reveal-region? 0= or output request length + < or if 0 exit then
    request 116 + @ request 72 + full-bet? 0=
    request 116 + @ request 72 + closes-preflop? 0= or if 0 exit then
    request 172 + @ 0<> if 0 exit then
    request 180 + @ to size request call-prepare-head + to start
    size 4 runs 1+ 4 * + < size 500000 > or
    size length call-prepare-head - <> or if 0 exit then
    start size + to end
    start reveal-u32@ to atom-size
    atom-size 1 < atom-size size 4 - runs 1+ 4 * - > or if 0 exit then
    start 4 + atom-size + to fragments
    end fragments - runs 1+ 4 * - runs atom-size * copies * + to serialized
    serialized 113 < output-start serialized + 4 + capacity > or if 0 exit then
    request output 0 write-bet-header
    7 output 87 + c!
    fragments end start 4 + atom-size output output-start +
    output output-start + serialized + runs copies checksig-expand-outputs 0= if 0 exit then
    request 116 + @ request 72 + output 101 + write-rebet-state
    output output-start + serialized + 4 erase
    output-start serialized + 4 + ;

: close-checksig-rebet ( request length output capacity -- size )
    checksig-close-runs 1 close-checksig-description ;

\ Seventeen original DLEQs each use two 256-round multiplication loops.
: close-checksig-mixed-rebet ( request length output capacity -- size )
    checksig-mixed-close-runs 256 close-checksig-description ;

\ Decode the original six 131-byte proofs and append their point coordinates.
\ Preserve the claimed card byte so the same data can be committed in the Flop.
: reveal-flop-bundle ( request length output capacity -- size )
    { request length output capacity | proof -- }
    length checksig-raw-bundle-size <> capacity checksig-bundle-size < or if 0 exit then
    request length reveal-region? 0= output capacity reveal-region? 0= or
    output request length + < or if 0 exit then
    checksig-flop-shares 0 do
        request i 131 * + to proof
        proof reveal-load-proof 0= if 0 exit then
        proof output i 227 * + reveal-encode-proof
    loop
    request checksig-raw-bundle-size 1- + c@ output checksig-bundle-size 1- + c!
    checksig-bundle-size ;

\ Concatenate the public statements and original proofs, then the input's
\ ALL|FORKID preimage. The spending Script verifies the proof equations.
: reveal-flop-native-packets ( request length output capacity count -- size )
    { request length output capacity count | data-size packet-size size preimage statement -- }
    count reveal-proof-request-size * to data-size
    count checksig-share-packet-size * to packet-size
    capacity packet-size < if 0 exit then
    request length reveal-region? 0= output capacity reveal-region? 0= or
    output request length + < or if 0 exit then
    length data-size - to size
    size 157 < size reveal-script-code-limit 160 + > or if 0 exit then
    request data-size + to preimage
    preimage size reveal-preimage-shape? 0= if 0 exit then
    preimage size reveal-load-digest 0= if 0 exit then
    count 0 do
        request i reveal-proof-request-size * + to statement
        statement statement 98 + reveal-load-statement 0= if 0 exit then
        reveal-second-products
        output i checksig-share-packet-size * + reveal-build-packets 0= if 0 exit then
    loop
    packet-size ;

: reveal-flop-packets ( request length output capacity -- size )
    checksig-lane-shares reveal-flop-native-packets ;

: reveal-flop-single-packets ( request length output capacity -- size )
    1 reveal-flop-native-packets ;

export close-checksig-rebet
export close-checksig-mixed-rebet
export reveal-flop-bundle
export reveal-flop-packets
export reveal-flop-single-packets
