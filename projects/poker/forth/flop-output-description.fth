REQUIRE reveal-proof.fth

bytes-param: flop-output-description-hash 32 ;

bsv-effect: flop-repeated-atom -- script ;
: flop-repeated-atom
    bsv-empty bsv-optimize? poker-proof-doublings 7 = or if
        reveal-optimized-round
    else
        reveal-joint-bit
    then ;

: flop-append-literal ( script -- script )
    ( Accumulator and description -> accumulator with one literal and unread description. )
    op-4 op-split op-swap script-le-unsigned op-split
    op-toaltstack op-cat op-fromaltstack ;

: flop-append-template-run ( script -- script )
    flop-append-literal op-fromaltstack op-dup op-toaltstack
    op-rot op-swap op-cat op-swap ;

: poker-expand-description ( script bytes cell -- script ) { code digest runs }
    ( Description -> exact output serialization with room for the game state. )
    code op-dup op-sha256 digest bsv-push op-equalverify
    op-0 op-swap
    flop-repeated-atom script>bytes bsv-push
    bsv-empty op-dup op-cat poker-proof-doublings script-append-repeated op-toaltstack
    bsv-empty flop-append-template-run runs script-append-repeated
    flop-append-literal op-0 op-equalverify op-fromaltstack op-drop ;

: flop-expand-output-description ( script -- script )
    flop-output-description-hash 36 poker-expand-description ;

: flop-write-prepared-state ( script -- script )
    ( Replace the first output's 100-byte game state after the amount and push prefixes. )
    13 bsv-num op-split 100 bsv-num op-split op-nip
    op-toaltstack op-swap op-cat op-fromaltstack op-cat ;
