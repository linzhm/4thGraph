REQUIRE BSV
REQUIRE e02-covenant.fth
REQUIRE stdlib/script-fragments.fth
REQUIRE stdlib/wallet/pels-successor.fth

bytes-param: preflop-state 100 ;
bytes-param: preflop-actors 198 ;
bytes-param: preflop-amount-sequence 12 ;

\ State: hand[32], seq/phase/actor/aggressor[4], raise[8], price[8], wagers[48].
\ Phase 0 is the opening raise, phase 1 is the five calls, and phase 2 is the board handoff.
: preflop-field ( script cell cell -- script ) { code start count }
    code start bsv-num op-split op-nip count bsv-num op-split op-drop ;

: preflop-multisig ( script -- script )
    op-6 6 0 do preflop-actors i 33 * 33 bytes-slice bsv-push loop op-6 op-checkmultisig ;

bsv-effect: preflop-fund -- script ;
: preflop-fund bsv-empty preflop-multisig ;

: poker-authorize-seat ( script cell -- script ) { code offset }
    ( preimage amount state signature -> preimage amount state )
    code op-dup op-size op-1sub op-split op-nip bytes-hex 41 bsv-push op-equalverify
    op-over offset 1 preflop-field script-le-unsigned 33 bsv-num op-mul
    preflop-actors bsv-push op-swap op-split op-nip 33 bsv-num op-split op-drop
    op-checksigverify ;

: preflop-authorize ( script -- script ) 34 poker-authorize-seat ;

: preflop-assert-inputs ( script -- script )
    ( Authenticated preimage fee-outpoint amount state -> preimage amount state. )
    ( Only the first input can be a preflop output. The second is the fee input. )
    op-2 op-roll op-size 36 bsv-num op-numequalverify
    op-3 op-pick 68 36 preflop-field op-swap op-cat op-hash256
    op-3 op-pick 4 32 preflop-field op-equalverify ;

: preflop-price ( script -- script )
    ( amount-LE state -> state full-raise-LE price-LE )
    op-swap op-size op-8 op-numequalverify script-le-unsigned
    op-over 33 1 preflop-field script-le-unsigned op-0 op-numequal op-if
        op-dup 4000 bsv-num 10001 bsv-num op-within op-verify
        op-dup op-8 op-num2bin op-swap 2000 bsv-num op-sub op-8 op-num2bin op-swap
    op-else
        op-over 44 8 preflop-field script-le-unsigned
        op-2 op-pick 34 1 preflop-field script-le-unsigned op-8 op-mul 52 bsv-num op-add
        op-3 op-pick op-swap op-split op-nip op-8 op-split op-drop script-le-unsigned
        op-over op-swap op-sub op-dup op-0 op-greaterthan op-verify
        op-2 op-roll op-numequalverify
        op-8 op-num2bin op-over 36 8 preflop-field op-swap
    op-endif ;

: preflop-next-state ( script -- script )
    ( amount-LE state -> new-state )
    preflop-price op-dup op-toaltstack op-cat op-toaltstack
    op-dup 0 32 preflop-field op-over 32 1 preflop-field script-le-unsigned op-1add
    op-dup op-1 op-num2bin op-rot op-swap op-cat op-swap
    op-6 op-numequal op-if
        bytes-hex 0201 bsv-push op-cat
    op-else
        bytes-hex 01 bsv-push op-cat
        op-over 34 1 preflop-field script-le-unsigned op-1add op-6 op-mod op-1 op-num2bin op-cat
    op-endif
    bytes-hex 03 bsv-push op-cat op-fromaltstack op-cat op-swap

    ( Replace only the acting seat's existing eight-byte wager. )
    op-dup 34 1 preflop-field script-le-unsigned op-8 op-mul
    op-swap 52 48 preflop-field op-swap op-split op-8 op-split op-nip
    op-fromaltstack op-swap op-cat op-cat op-cat ;

: poker-assert-successor ( script cell bytes -- script ) { code prefix-size state-push }
    ( Authenticated preimage new-state -> nothing. Reuse the actual locking bytecode. )
    code op-swap op-size 52 bsv-num op-sub op-split pels-assert-all
    op-dup 44 4 preflop-field bytes-hex 00000000 bsv-push op-equalverify
    op-dup 0 12 preflop-field preflop-amount-sequence bsv-push op-equalverify
    pels-save-output-hash op-drop pels-read-script-code
    prefix-size bsv-num op-split op-nip op-swap
    state-push bsv-push op-swap op-cat op-swap op-cat
    op-size pels-script-size op-swap op-cat
    preflop-amount-sequence 0 8 bytes-slice bsv-push op-swap op-cat
    op-hash256 op-fromaltstack op-equalverify ;

: preflop-assert-successor ( script -- script ) 102 bytes-hex 4c64 poker-assert-successor ;

bsv-effect: preflop-lock -- script ;
: preflop-lock
    bsv-empty preflop-state bsv-push
    op-dup 33 1 preflop-field script-le-unsigned op-2 op-numequal op-if
        op-drop preflop-multisig
    op-else
        op-depth op-5 op-numequalverify
        op-swap preflop-authorize
        op-3 op-pick poker-preimage-check preflop-assert-inputs
        preflop-next-state preflop-assert-successor op-1
    op-endif ;
