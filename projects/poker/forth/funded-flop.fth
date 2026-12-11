REQUIRE preflop-lock.fth
REQUIRE reveal-proof.fth

bytes-param: flop-template-hash 32 ;
bytes-param: flop-deck 32 ;
bytes-param: flop-contexts 576 ;
bytes-param: flop-cipher-points 483 ;

: flop-serialize-output ( script -- script )
    op-size pels-script-size op-swap op-cat
    preflop-amount-sequence 0 8 bytes-slice bsv-push op-swap op-cat ;

: flop-assert-output-hash ( script -- script )
    ( Authenticated preimage hashOutputs -> nothing. )
    op-swap op-size 52 bsv-num op-sub op-split op-nip pels-assert-all
    op-dup 44 4 poker-read-bytes bytes-hex 00000000 bsv-push op-equalverify
    op-dup 0 12 poker-read-bytes preflop-amount-sequence bsv-push op-equalverify
    pels-save-output-hash op-drop op-fromaltstack op-equalverify ;

: flop-assert-output ( script -- script )
    flop-serialize-output op-hash256 flop-assert-output-hash ;

bsv-effect: preflop-funded-lock -- script ;
: preflop-funded-lock
    ( The last Call additionally supplies the Flop verifier committed at Activate. )
    bsv-empty preflop-state bsv-push
    op-dup 32 1 poker-read-bytes script-le-unsigned op-5 op-numequal op-if
        op-depth op-6 op-numequalverify
        op-swap op-dup op-sha256 flop-template-hash bsv-push op-equalverify op-toaltstack
        op-swap preflop-authorize
        op-3 op-pick poker-preimage-check poker-check-game-and-fee preflop-next-state
        bytes-hex 4c64 bsv-push op-swap op-cat op-fromaltstack op-cat
        flop-assert-output
    op-else
        op-depth op-5 op-numequalverify
        op-swap preflop-authorize
        op-3 op-pick poker-preimage-check poker-check-game-and-fee
        preflop-next-state preflop-assert-successor
    op-endif op-1 ;

: flop-card ( script cell -- script ) { code index }
    ( Consume the bundle for this exact deck slot and return its verified card byte. )
    code
    flop-contexts index 192 * 192 bytes-slice
    flop-cipher-points index 161 * 33 bytes-slice
    flop-cipher-points index 161 * 33 + 32 bytes-slice
    flop-cipher-points index 161 * 65 + 32 bytes-slice
    flop-cipher-points index 161 * 97 + 32 bytes-slice
    flop-cipher-points index 161 * 129 + 32 bytes-slice reveal-card-equations
    1362 1 reveal-part op-nip ;

: flop-distinct ( script -- script )
    ( Three card bytes -> nothing. )
    op-1 op-split op-1 op-split
    op-2 op-pick op-over op-equal op-not op-verify
    op-2dup op-equal op-not op-verify
    op-drop op-equal op-not op-verify ;

: flop-next-check-by-sequence ( script cell -- script ) { code relative }
    ( Preserve the 132-byte preflop/deck context. Advance the flop betting actor or complete the round. )
    code op-dup 0 132 poker-read-bytes op-over 132 1 poker-read-bytes script-le-unsigned op-1add
    op-dup op-1 op-num2bin op-rot op-swap op-cat op-swap
    relative if op-2 op-pick 32 1 poker-read-bytes script-le-unsigned poker-table-seats 1+ bsv-num op-add else 13 bsv-num then
    op-numequal op-if
        bytes-hex 010201 bsv-push op-cat
    op-else
        bytes-hex 0101 bsv-push op-cat
        op-over 135 1 poker-read-bytes script-le-unsigned op-1add poker-table-seats bsv-num op-mod op-1 op-num2bin op-cat
    op-endif
    op-swap 136 3 poker-read-bytes op-cat ;

: flop-check-spend ( script cell -- script ) { code relative }
    code op-depth op-4 op-numequalverify
    op-dup 133 2 poker-read-bytes bytes-hex 0101 bsv-push op-equalverify
    op-swap 135 poker-authorize-seat
    op-2 op-pick poker-preimage-check
    op-0 op-swap poker-check-game-and-fee op-nip
    relative flop-next-check-by-sequence 141 bytes-hex 4c8b poker-assert-successor op-1 ;

: flop-betting-code ( script cell -- script ) { code relative }
    ( The lock prefix has pushed the 139-byte flop state. The only betting action here is Check. )
    code op-dup 134 1 poker-read-bytes script-le-unsigned op-2 op-numequal op-if
        op-drop preflop-multisig
    op-else
        relative flop-check-spend
    op-endif ;

bsv-effect: flop-betting-template -- script ;
: flop-betting-template bsv-empty 0 flop-betting-code ;

bsv-effect: flop-relative-betting-template -- script ;
: flop-relative-betting-template bsv-empty 1 flop-betting-code ;

: flop-successor-with-template ( script cell bytes -- script ) { code relative template }
    ( Three verified card bytes and the preflop state -> next-lock. )
    ( Snapshot, committed deck, sequence/street/phase/actor, three card bytes. )
    code flop-deck bsv-push op-cat
    relative if
        op-dup 32 1 poker-read-bytes script-le-unsigned op-1add op-1 op-num2bin op-cat
    then
    op-dup 44 8 poker-read-bytes script-le-unsigned 10000 bsv-num op-numequal op-if
        relative if bytes-hex 010201 else bytes-hex 07010201 then bsv-push
    op-else
        relative if bytes-hex 010101 else bytes-hex 07010101 then bsv-push
    op-endif
    op-cat op-swap op-cat
    bytes-hex 4c8b bsv-push op-swap op-cat
    template bsv-push op-cat ;

: flop-successor-code ( script cell -- script ) { code relative }
    code relative relative if flop-relative-betting-template else flop-betting-template then
    script>bytes flop-successor-with-template ;

: flop-successor-lock ( script -- script ) 0 flop-successor-code ;

bsv-effect: flop-guard -- script ;
: flop-guard
    ( verified-cards actor-signature fee-outpoint preimage state -> success )
    bsv-empty op-3 op-roll preflop-authorize
    op-2swap op-rot op-rot op-swap
    op-3 op-pick poker-preimage-check poker-check-game-and-fee
    op-over flop-distinct flop-successor-lock flop-assert-output op-1 ;

bsv-effect: flop-template -- script ;
: flop-template
    ( The actual prevout pushes the preflop state before this template. )
    ( Input: preimage, fee outpoint, actor signature, and slots 13, 14, 15. )
    bsv-empty op-depth op-7 op-numequalverify
    op-toaltstack op-5 op-roll op-toaltstack op-4 op-roll op-toaltstack
    op-3 op-roll op-toaltstack op-toaltstack op-toaltstack
    0 flop-card op-fromaltstack op-swap op-toaltstack
    1 flop-card op-fromaltstack op-swap op-cat op-fromaltstack op-swap op-toaltstack
    2 flop-card op-fromaltstack op-swap op-cat
    op-fromaltstack op-fromaltstack op-fromaltstack op-fromaltstack
    op-codeseparator flop-guard bsv-cat-code ;
