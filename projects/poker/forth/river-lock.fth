REQUIRE turn-lock.fth

bytes-param: river-proof-descriptions 64 ;
bytes-param: river-wait-hash 32 ;
bytes-param: turn-betting-hash 32 ;

bsv-effect: river-wait-code -- script ;
: river-wait-code
    bsv-empty 2 river-proof-descriptions board-authenticate-reveal
    3 4 board-next-state
    bytes-hex 4c8d bsv-push op-swap op-cat turn-handoff-code script>bytes bsv-push op-cat
    board-assert-successor ;

: board-next-check ( script cell cell -- script ) { code street cards }
    ( Turn state -> incremented sequence, next actor or river wait, same board. )
    code op-dup 0 132 poker-read-bytes
    op-over 132 1 poker-read-bytes script-le-unsigned op-1add op-1 op-num2bin op-cat
    op-over 135 1 poker-read-bytes script-le-unsigned op-dup op-0 op-numequal op-if
        op-drop street 1 cell>le-bytes bytes-hex 0201 bytes-cat bsv-push
    op-else
        op-1add poker-table-seats bsv-num op-mod op-1 op-num2bin street 1 cell>le-bytes bytes-hex 01 bytes-cat bsv-push op-swap op-cat
    op-endif
    op-cat op-swap 136 cards poker-read-bytes op-cat ;

: board-check-code ( script cell cell bytes -- script ) { code street cards next-hash }
    ( Preimage, fee outpoint, signature, optional river code, locked state. )
    code op-dup 133 2 poker-read-bytes street 1 cell>le-bytes bytes-hex 01 bytes-cat bsv-push op-equalverify
    op-dup 135 1 poker-read-bytes script-le-unsigned op-0 op-numequal op-if
        op-depth op-5 op-numequalverify
        op-swap op-dup op-sha256 next-hash bsv-push op-equalverify op-toaltstack
    op-else
        op-depth op-4 op-numequalverify op-0 op-toaltstack
    op-endif
    op-swap 135 poker-authorize-seat
    op-2 op-pick poker-preimage-check op-0 op-swap poker-check-game-and-fee op-nip
    street cards board-next-check
    op-fromaltstack op-dup op-if
        op-swap bytes-hex 4c cards 136 + 1 cell>le-bytes bytes-cat bsv-push op-swap op-cat op-swap op-cat flop-assert-output
    op-else
        op-drop cards 138 + bytes-hex 4c cards 136 + 1 cell>le-bytes bytes-cat poker-assert-successor
    op-endif op-1 ;

bsv-effect: turn-check-code -- script ;
: turn-check-code bsv-empty 2 4 river-wait-hash board-check-code ;

: board-reveal-with-templates ( script cell cell bytes bytes bytes -- script ) { code street cards descriptions wait-hash betting-hash }
    ( The template is selected by the authenticated all-in state. )
    code op-depth op-9 op-numequalverify
    op-swap op-dup op-sha256
    op-2 op-pick 44 8 poker-read-bytes script-le-unsigned 10000 bsv-num op-numequal op-if
        wait-hash bsv-push
    op-else
        betting-hash bsv-push
    op-endif op-equalverify op-toaltstack
    street descriptions board-authenticate-reveal
    street 1+ cards board-next-state
    bytes-hex 4c cards 137 + 1 cell>le-bytes bytes-cat bsv-push op-swap op-cat op-fromaltstack op-cat
    board-assert-successor ;

: turn-reveal-with-river ( script -- script )
    1 3 turn-proof-descriptions river-wait-hash turn-betting-hash board-reveal-with-templates ;

bsv-effect: river-enabled-flop-betting -- script ;
: river-enabled-flop-betting
    bsv-empty op-dup 134 1 poker-read-bytes script-le-unsigned op-2 op-numequal op-if
        turn-reveal-with-river
    op-else
        1 flop-check-spend
    op-endif ;

bsv-effect: river-enabled-flop-game -- script ;
: river-enabled-flop-game
    bsv-empty flop-sibling-authenticate
    1 river-enabled-flop-betting script>bytes flop-assert-sharded-successor-with-template ;
