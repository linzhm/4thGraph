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

: turn-next-check ( script -- script )
    ( Turn state -> incremented sequence, next actor or river wait, same board. )
    op-dup 0 132 poker-read-bytes
    op-over 132 1 poker-read-bytes script-le-unsigned op-1add op-1 op-num2bin op-cat
    op-over 135 1 poker-read-bytes script-le-unsigned op-dup op-0 op-numequal op-if
        op-drop bytes-hex 020201 bsv-push
    op-else
        op-1add op-6 op-mod op-1 op-num2bin bytes-hex 0201 bsv-push op-swap op-cat
    op-endif
    op-cat op-swap 136 4 poker-read-bytes op-cat ;

bsv-effect: turn-check-code -- script ;
: turn-check-code
    ( Preimage, fee outpoint, signature, optional river code, locked state. )
    bsv-empty op-dup 133 2 poker-read-bytes bytes-hex 0201 bsv-push op-equalverify
    op-dup 135 1 poker-read-bytes script-le-unsigned op-0 op-numequal op-if
        op-depth op-5 op-numequalverify
        op-swap op-dup op-sha256 river-wait-hash bsv-push op-equalverify op-toaltstack
    op-else
        op-depth op-4 op-numequalverify op-0 op-toaltstack
    op-endif
    op-swap 135 poker-authorize-seat
    op-2 op-pick poker-preimage-check op-0 op-swap poker-check-game-and-fee op-nip
    turn-next-check
    op-fromaltstack op-dup op-if
        op-swap bytes-hex 4c8c bsv-push op-swap op-cat op-swap op-cat flop-assert-output
    op-else
        op-drop 142 bytes-hex 4c8c poker-assert-successor
    op-endif op-1 ;

: turn-reveal-with-river ( script -- script )
    ( The template is selected by the authenticated all-in state. )
    op-depth op-9 op-numequalverify
    op-swap op-dup op-sha256
    op-2 op-pick 44 8 poker-read-bytes script-le-unsigned 10000 bsv-num op-numequal op-if
        river-wait-hash bsv-push
    op-else
        turn-betting-hash bsv-push
    op-endif op-equalverify op-toaltstack
    1 turn-proof-descriptions board-authenticate-reveal
    2 3 board-next-state
    bytes-hex 4c8c bsv-push op-swap op-cat op-fromaltstack op-cat
    board-assert-successor ;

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
