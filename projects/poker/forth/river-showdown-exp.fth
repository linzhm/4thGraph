REQUIRE preflop-lock.fth

\ This lock starts at the archived six-signature River handoff. Its Check path
\ keeps the hand, deck, contributions and five verified cards in the successor.
: river-check-next ( script -- script )
    op-dup 0 132 poker-read-bytes
    op-over 132 1 poker-read-bytes script-le-unsigned op-1add op-1 op-num2bin op-cat
    op-over 135 1 poker-read-bytes script-le-unsigned op-dup op-0 op-numequal op-if
        op-drop bytes-hex 0303ff bsv-push
    op-else
        op-1add op-6 op-mod op-1 op-num2bin bytes-hex 0301 bsv-push op-swap op-cat
    op-endif
    op-cat op-swap 136 5 poker-read-bytes op-cat ;

bsv-effect: river-check-exp -- script ;
: river-check-exp
    bsv-empty op-dup 133 2 poker-read-bytes bytes-hex 0301 bsv-push op-equal op-if
        op-depth op-4 op-numequalverify
        op-swap 135 poker-authorize-seat
        op-2 op-pick poker-preimage-check op-0 op-swap poker-check-game-and-fee op-nip
        river-check-next 143 bytes-hex 4c8d poker-assert-successor op-1
    op-else
        op-dup 133 3 poker-read-bytes bytes-hex 0303ff bsv-push op-equalverify
        op-drop preflop-multisig
    op-endif ;
