REQUIRE sharded-flop.fth
REQUIRE flop-output-description.fth

: flop-expand-table-description ( script -- script )
    flop-output-description-hash poker-table-seats 6 * poker-expand-description ;

: flop-assert-sibling-inputs ( script cell -- script ) { code index }
    ( Fee outpoint, authenticated preimage -> nothing. )
    code op-over op-size 36 bsv-num op-numequalverify op-drop
    op-dup 68 36 poker-read-bytes 32 bsv-num op-split
    index 4 cell>le-bytes bsv-push op-equalverify
    op-dup bytes-hex 00000000 bsv-push op-cat
    op-3 op-pick op-rot shard-count flop-ordered-inputs
    op-over 4 32 poker-read-bytes op-equalverify op-2drop ;

bsv-effect: flop-sibling-shard-guard -- script ;
: flop-sibling-shard-guard
    bsv-empty flop-assert-shard-output op-2 op-roll op-drop
    shard-index 1+ flop-assert-sibling-inputs op-1 ;

bsv-effect: flop-sibling-shard-lock -- script ;
: flop-sibling-shard-lock
    ( Preimage, fee outpoint, serialized outputs, proof bundle. )
    bsv-empty op-depth op-4 op-numequalverify
    op-3 op-roll op-toaltstack op-2 op-roll op-toaltstack op-swap op-toaltstack
    shard-card shard-index 2 mod poker-lane-card
    op-fromaltstack op-0 op-fromaltstack op-fromaltstack
    op-codeseparator flop-sibling-shard-guard bsv-cat-code ;

: flop-sibling-authenticate ( script -- script ) { code }
    ( Preimage, fee outpoint, cards, three bundle digests, signature, state. )
    code op-depth op-6 op-numequalverify
    op-2 op-roll op-size 96 bsv-num op-numequalverify op-toaltstack
    op-2 op-roll op-size op-3 op-numequalverify op-dup flop-distinct op-toaltstack
    op-swap preflop-authorize op-toaltstack
    op-swap op-dup poker-preimage-check op-dup op-toaltstack
    0 flop-assert-sibling-inputs
    op-fromaltstack op-fromaltstack op-fromaltstack op-fromaltstack ;

: flop-sibling-game ( script cell -- script ) { code relative }
    code flop-sibling-authenticate relative flop-assert-sharded-successor-code ;

bsv-effect: flop-sibling-game-code -- script ;
: flop-sibling-game-code bsv-empty 0 flop-sibling-game ;

bsv-effect: preflop-sibling-lock -- script ;
: preflop-sibling-lock
    bsv-empty preflop-state bsv-push
    op-dup 32 1 poker-read-bytes script-le-unsigned op-5 op-numequal op-if
        op-depth op-6 op-numequalverify
        op-swap op-toaltstack op-swap preflop-authorize
        op-3 op-pick poker-preimage-check poker-check-game-and-fee preflop-next-state
        op-fromaltstack flop-expand-table-description flop-write-prepared-state
        op-hash256 flop-assert-output-hash
    op-else
        op-depth op-5 op-numequalverify
        op-swap preflop-authorize
        op-3 op-pick poker-preimage-check poker-check-game-and-fee
        preflop-next-state preflop-assert-successor
    op-endif op-1 ;
