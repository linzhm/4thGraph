REQUIRE rebet-flop.fth

bytes-param: turn-proof-descriptions 64 ;
bytes-param: turn-lane 1 ;

: turn-commitment-prefix ( -- bytes ) bytes-hex 000000000000000024006a21 ;

bsv-effect: turn-proof-guard -- script ;
: turn-proof-guard
    ( Bundle digest, serialized outputs, waiting-game outpoint, fee outpoint, preimage. )
    bsv-empty turn-commitment-prefix 12 45 13 poker-assert-shard-output
    op-over op-size 36 bsv-num op-numequalverify op-drop
    op-dup 68 36 poker-read-bytes 32 bsv-num op-split
    turn-lane byte>cell 4 cell>le-bytes bsv-push op-equalverify
    op-swap op-toaltstack 2 0 poker-ordered-inputs
    op-fromaltstack 4 32 poker-read-bytes op-equalverify op-1 ;

bsv-effect: turn-proof-code -- script ;
: turn-proof-code
    ( Each published script has pushed the exact waiting-game outpoint. )
    bsv-empty op-depth op-5 op-numequalverify op-toaltstack
    op-3 op-roll op-toaltstack op-2 op-roll op-toaltstack op-swap op-toaltstack
    0 turn-lane byte>cell poker-lane-card
    op-fromaltstack op-fromaltstack op-fromaltstack op-fromaltstack op-rot op-rot
    op-codeseparator turn-proof-guard bsv-cat-code ;

: board-prepared-output ( script bytes cell -- script ) { code digest lane }
    ( Compressed proof code and waiting-game outpoint -> serialized 1,000 sat output. )
    code op-toaltstack digest lane poker-lane-runs poker-expand-description
    op-fromaltstack bytes-hex 24 bsv-push op-swap op-cat op-swap op-cat
    op-size pels-script-size op-swap op-cat 1000 8 cell>le-bytes bsv-push op-swap op-cat ;

: board-assert-inputs ( script cell -- script ) { code count }
    ( Fee outpoint, reconstructed proof-parent hash, authenticated preimage -> preimage. )
    code op-2 op-pick op-size 36 bsv-num op-numequalverify op-drop
    op-dup 68 36 poker-read-bytes op-3 op-pick op-3 op-pick count 0 poker-ordered-inputs
    op-over 4 32 poker-read-bytes op-equalverify op-nip op-nip ;

bsv-effect: turn-handoff-code -- script ;
: turn-handoff-code bsv-empty op-drop preflop-multisig ;

: board-next-state ( script cell cell -- script ) { code street cards }
    ( Preimage, card and digest, flop state. )
    code op-over op-size 33 bsv-num op-numequalverify op-drop
    op-over 0 1 poker-read-bytes
    cards 0 do op-over i 136 + 1 poker-read-bytes op-over op-equal op-not op-verify loop
    op-toaltstack
    op-dup 0 132 poker-read-bytes
    op-over 132 1 poker-read-bytes script-le-unsigned op-1add op-1 op-num2bin op-cat
    op-over 44 8 poker-read-bytes script-le-unsigned 10000 bsv-num op-numequal op-if
        street 1 cell>le-bytes bytes-hex 0201 bytes-cat bsv-push
    op-else
        street 1 cell>le-bytes bytes-hex 0101 bytes-cat bsv-push
    op-endif
    op-cat op-swap 136 cards poker-read-bytes op-cat op-fromaltstack op-cat ;

: board-assert-successor ( script -- script )
    flop-serialize-output
    op-swap turn-commitment-prefix bsv-push op-swap op-cat op-cat
    op-hash256 flop-assert-output-hash op-1 ;

: turn-assert-successor ( script -- script )
    2 3 board-next-state
    bytes-hex 4c8c bsv-push op-swap op-cat turn-handoff-code script>bytes bsv-push op-cat
    board-assert-successor ;

: board-assert-proof-prefix ( script cell -- script ) { code outputs }
    ( Exactly one input with a one-byte script length, then exactly two outputs. )
    code op-dup 0 5 poker-read-bytes bytes-hex 0200000001 bsv-push op-equalverify
    op-dup 41 1 poker-read-bytes script-le-unsigned
    op-dup 253 bsv-num op-lessthan op-verify
    47 bsv-num op-add op-over op-size op-nip op-numequalverify
    op-dup op-size op-5 op-sub op-split op-nip bytes-hex ffffffff outputs 1 cell>le-bytes bytes-cat bsv-push op-equalverify ;

: board-authenticate-reveal ( script cell bytes -- script ) { code street descriptions }
    ( Fee outpoint, proof-parent prefix, two descriptions, card+digest, preimage, signature, state. )
    code op-depth op-8 op-numequalverify
    op-dup 133 2 poker-read-bytes street 1 cell>le-bytes bytes-hex 02 bytes-cat bsv-push op-equalverify
    op-swap 135 poker-authorize-seat op-toaltstack
    op-dup poker-preimage-check
    op-dup 68 36 poker-read-bytes op-rot op-toaltstack op-swap op-toaltstack
    op-rot op-over descriptions 0 32 bytes-slice 0 board-prepared-output op-toaltstack
    descriptions 32 32 bytes-slice 1 board-prepared-output op-fromaltstack op-swap op-cat
    op-swap 2 board-assert-proof-prefix op-swap op-cat
    bytes-hex 00000000 bsv-push op-cat op-hash256 op-fromaltstack
    2 board-assert-inputs op-fromaltstack op-fromaltstack ;

: turn-reveal-spend ( script -- script )
    1 turn-proof-descriptions board-authenticate-reveal turn-assert-successor ;

bsv-effect: turn-enabled-flop-betting -- script ;
: turn-enabled-flop-betting
    bsv-empty op-dup 134 1 poker-read-bytes script-le-unsigned op-2 op-numequal op-if
        turn-reveal-spend
    op-else
        1 flop-check-spend
    op-endif ;

bsv-effect: turn-enabled-flop-game -- script ;
: turn-enabled-flop-game
    bsv-empty flop-sibling-authenticate
    1 turn-enabled-flop-betting script>bytes flop-assert-sharded-successor-with-template ;
