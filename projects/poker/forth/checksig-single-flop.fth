REQUIRE checksig-flop.fth

: flop-single-checksig? ( -- cell ) shard-index 0= ;

: flop-legacy-seat ( script cell -- script ) { code seat }
    code op-over seat 227 * 227 reveal-part
    flop-contexts shard-card 192 * seat 32 * + 32 bytes-slice
    reveal-board-keys seat 33 * 33 bytes-slice
    reveal-board-keys-xy seat 64 * 32 bytes-slice
    reveal-board-keys-xy seat 64 * 32 + 32 bytes-slice
    flop-cipher-points shard-card 161 * 33 bytes-slice
    flop-cipher-points shard-card 161 * 33 + 32 bytes-slice
    flop-cipher-points shard-card 161 * 65 + 32 bytes-slice
    reveal-check op-drop ;

bsv-effect: flop-single-checksig-guard -- script ;
: flop-single-checksig-guard
    bsv-empty flop-single-checksig? if 30 else 0 then flop-checksig-guard ;

bsv-effect: flop-single-checksig-lock -- script ;
: flop-single-checksig-lock
    bsv-empty flop-single-checksig? if 2688 else 0 then flop-checksig-lane-input
    3 0 do
        flop-single-checksig? i 0= and if 0 0 flop-checksig-seat
        else shard-index 2 mod 3 * i + flop-legacy-seat then
    loop
    flop-single-checksig-guard flop-checksig-lane-tail ;

: flop-expand-single-checksig-description ( script -- script )
    op-dup op-sha256 flop-output-description-hash bsv-push op-equalverify
    op-4 op-split op-swap script-le-unsigned op-split op-swap
    bsv-empty op-dup op-cat 8 script-append-repeated op-toaltstack
    op-0 op-swap
    bsv-empty flop-append-template-run 34 script-append-repeated
    flop-append-literal op-0 op-equalverify op-fromaltstack op-drop ;

bsv-effect: preflop-single-checksig-rebet-lock -- script ;
: preflop-single-checksig-rebet-lock
    bsv-empty preflop-state bsv-push op-codeseparator
    bsv-empty flop-expand-single-checksig-description preflop-rebet-with-description ;
