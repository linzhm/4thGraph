REQUIRE sibling-flop.fth

: rebet-check-target ( script -- script )
    ( Current state and numeric target. Require an increase in the actor's wager. )
    op-dup op-0 10001 bsv-num op-within op-verify
    op-over 33 1 poker-read-bytes script-le-unsigned op-2 op-lessthan op-verify
    op-over 34 1 poker-read-bytes script-le-unsigned op-8 op-mul 52 bsv-num op-add
    op-2 op-pick op-swap op-split op-nip op-8 op-split op-drop script-le-unsigned
    op-over op-swap op-greaterthan op-verify ;

: rebet-fields ( script -- script )
    ( Target in wire bytes, state -> state, price, increment, last aggressor. )
    op-swap op-size op-8 op-numequalverify script-le-unsigned rebet-check-target
    op-over 44 8 poker-read-bytes script-le-unsigned
    op-over op-over op-greaterthan op-if
        op-over op-swap op-sub
        op-2 op-pick 36 8 poker-read-bytes script-le-unsigned
        op-over op-swap op-greaterthanorequal op-verify
        op-8 op-num2bin op-swap op-8 op-num2bin op-swap
        op-2 op-pick 34 1 poker-read-bytes
    op-else
        op-numequalverify
        op-dup 33 1 poker-read-bytes script-le-unsigned op-1 op-numequalverify
        op-dup 44 8 poker-read-bytes op-over 36 8 poker-read-bytes
        op-2 op-pick 35 1 poker-read-bytes
    op-endif ;

: rebet-next-state ( script -- script )
    ( The opening raise and later full raises reset the clockwise response orbit. )
    op-dup 32 1 poker-read-bytes script-le-unsigned 119 bsv-num op-lessthan op-verify
    rebet-fields
    op-3 op-pick 0 32 poker-read-bytes
    4 script-pick-depth 32 1 poker-read-bytes script-le-unsigned op-1add op-1 op-num2bin op-cat
    4 script-pick-depth 34 1 poker-read-bytes script-le-unsigned op-1add poker-table-seats bsv-num op-mod
    op-2 op-pick script-le-unsigned op-over op-numequal op-if
        op-drop bytes-hex 0201 bsv-push
    op-else
        op-1 op-num2bin bytes-hex 01 bsv-push op-swap op-cat
    op-endif
    op-cat op-over op-cat op-2 op-pick op-cat op-3 op-pick op-cat
    4 script-pick-depth 34 1 poker-read-bytes script-le-unsigned op-8 op-mul
    5 script-pick-depth 52 48 poker-read-bytes op-swap op-split op-8 op-split op-nip
    5 script-pick-depth op-swap op-cat op-cat op-cat
    op-toaltstack op-2drop op-2drop op-fromaltstack ;

: rebet-continuing-output ( script -- script )
    ( Read the stable program from the authenticated preimage after the state separator. )
    op-over op-size 52 bsv-num op-sub op-split op-drop pels-read-script-code
    op-swap bytes-hex 4c64 bsv-push op-swap op-cat
    bytes-hex ab bsv-push op-cat op-swap op-cat flop-serialize-output ;

: preflop-rebet-with-description ( script script -- script ) { code expand }
    ( Preimage, fee outpoint, target, signature, optional description, locked state. )
    code op-depth op-6 op-numequal op-if
        op-swap op-toaltstack
    op-else
        op-depth op-5 op-numequalverify op-0 op-toaltstack
    op-endif
    op-swap preflop-authorize
    op-3 op-pick poker-preimage-check poker-check-game-and-fee
    rebet-next-state
    op-dup 33 1 poker-read-bytes script-le-unsigned op-2 op-numequal op-if
        op-fromaltstack expand bsv-cat-code flop-write-prepared-state
    op-else
        op-fromaltstack op-0 op-equalverify rebet-continuing-output
    op-endif
    op-hash256 flop-assert-output-hash op-1 ;

bsv-effect: preflop-rebet-code -- script ;
: preflop-rebet-code
    bsv-empty bsv-empty flop-expand-table-description preflop-rebet-with-description ;

bsv-effect: preflop-rebet-lock -- script ;
: preflop-rebet-lock
    bsv-empty preflop-state bsv-push op-codeseparator preflop-rebet-code bsv-cat-code ;

bsv-effect: flop-rebet-game-code -- script ;
: flop-rebet-game-code bsv-empty 1 flop-sibling-game ;
