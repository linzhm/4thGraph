REQUIRE rolling_settlement.fth

( The pair stores cumulative paid P; the A output holds one satoshi plus the remaining stake. )

: incremental-credential ( script -- script )
    credential-amount bsv-push exit-uint op-1 op-sub op-8 op-num2bin
;

: incremental-pair-role ( script -- script )
    0 1 state-field op-dup bytes-hex 00 bsv-push op-equal
    op-swap bytes-hex 01 bsv-push op-equal op-boolor op-verify
    0 1 state-field bytes-hex 000000 bsv-push op-cat
    100 4 preimage-field op-equalverify
;

: incremental-pair-prevouts ( script -- script )
    68 32 preimage-field op-dup bytes-hex 00000000 bsv-push op-cat
    op-swap bytes-hex 01000000 bsv-push op-cat op-cat
    op-3 op-pick op-cat op-hash256 4 32 preimage-field op-equalverify
;

: incremental-pair-inputs ( script -- script )
    incremental-pair-role
    93 4 state-field paid-transfer-height-slot bsv-push op-equalverify
    incremental-pair-prevouts
;

: incremental-check-held ( script -- script )
    ( Runtime: funding payload state heldLE8 -- funding payload state. )
    op-over 0 1 take-field bytes-hex 00 bsv-push op-equal
    op-if op-drop incremental-credential
    op-else exit-uint op-1 op-add op-8 op-num2bin op-endif
    0 8 trailer-field op-equalverify
;

: incremental-pair-outputs ( script -- script )
    ( Runtime: A amountLE8 next pair fields -- serialized C and A outputs. )
    op-dup bytes-hex 00 bsv-push op-swap op-cat exit-lock
    incremental-credential op-swap op-cat
    op-swap bytes-hex 01 bsv-push op-swap op-cat exit-lock
    op-2 op-roll op-swap op-cat op-cat
;

: incremental-append-held ( script -- script )
    ( Runtime: funding payload state outputs heldLE8 -- funding payload state outputs. )
    op-dup exit-uint op-0 op-numequal
    op-if op-drop
    op-else op-2 op-pick 33 20 take-field settlement-p2pkh-output op-cat op-endif
;

: incremental-open ( script -- script )
    op-depth op-3 op-numequalverify
    op-dup exit-free-state bsv-push op-equalverify
    100 4 preimage-field bytes-hex 00000000 bsv-push op-equalverify
    0 8 trailer-field credential-amount bsv-push op-equalverify
    68 36 preimage-field op-3 op-pick op-cat op-hash256 4 32 preimage-field op-equalverify
    44 4 trailer-field bytes-hex 00000000 bsv-push op-equalverify

    op-over op-size 64 bsv-num op-numequalverify op-drop
    op-over 60 4 take-field paid-transfer-height-slot bsv-push op-equalverify
    op-over 52 8 take-field exit-price-floor bsv-push op-equalverify
    exit-price-floor bsv-push positive-satoshis op-drop
    exit-domain bsv-push 68 36 preimage-field op-cat
    op-2 op-pick 60 4 take-field op-cat op-sha256 op-2 op-pick op-cat
    bytes-hex 0100000000000000 bsv-push op-swap incremental-pair-outputs
    exit-price-floor bsv-push payout-hash bsv-push settlement-p2pkh-output op-cat
    op-hash256 12 32 trailer-field op-equalverify
;

: incremental-bid ( script -- script )
    op-depth op-3 op-numequalverify
    op-over op-size 68 bsv-num op-numequalverify op-drop
    44 4 trailer-field bytes-hex 00000000 bsv-push op-equalverify
    op-over 60 8 take-field incremental-check-held

    ( Derive both quotes and require a minimum ten-percent increase. )
    85 8 state-field positive-satoshis op-2 op-pick 60 8 take-field exit-uint op-add
    op-dup 2100000000000000 bsv-num op-lessthanorequal op-verify
    op-2 op-pick 52 8 take-field positive-satoshis
    op-2dup 10 bsv-num op-mul op-swap 11 bsv-num op-mul op-greaterthanorequal op-verify

    ( Store the old quote as P, and hold the quote increase in A. )
    op-over op-sub op-1 op-add op-8 op-num2bin
    op-over op-8 op-num2bin
    op-3 op-pick 1 32 take-field op-5 op-pick 0 52 take-field op-cat op-swap op-cat
    op-3 op-pick 93 4 take-field op-cat incremental-pair-outputs

    op-swap op-8 op-num2bin op-2 op-pick 33 20 take-field settlement-p2pkh-output op-cat
    op-2 op-pick 60 8 take-field incremental-append-held
    op-hash256 12 32 trailer-field op-equalverify
;

: incremental-settle-context ( script -- script )
    rolling-clock-signature
    op-over 0 1 take-field bytes-hex 01 bsv-push op-equalverify
    op-over 1 4 take-field exit-uint 1007 bsv-num op-add
    op-dup 500000000 bsv-num op-lessthan op-verify
    44 4 trailer-field exit-uint op-numequalverify
    8 4 trailer-field bytes-hex feffffff bsv-push op-equalverify
    op-over 37 8 take-field incremental-check-held
    85 8 state-field positive-satoshis op-2 op-pick 37 8 take-field exit-uint op-add
    2100000000000000 bsv-num op-lessthanorequal op-verify
;

: incremental-observation-output ( script -- script )
    op-2 op-pick 1 36 take-field
    bytes-hex 00000000000000002b006a28594e5343 bsv-push op-swap op-cat op-cat
;

: incremental-settle ( script -- script )
    incremental-settle-context
    1 84 state-field bytes-hex 03 bsv-push op-swap op-cat
    bytes-hex 140000000000000000000000 bsv-push op-cat lifecycle-reserve-output
    incremental-observation-output
    op-2 op-pick 37 8 take-field incremental-append-held
    op-hash256 12 32 trailer-field op-equalverify
;

: incremental-auction ( script -- script )
    op-swap op-toaltstack exit-context
    0 1 state-field bytes-hex 02 bsv-push op-equal
    op-if incremental-open op-else
        0 1 state-field bytes-hex 03 bsv-push op-equal
        op-if
            op-depth op-3 op-numequalverify
            0 1 lifecycle-intent-field bytes-hex 04 bsv-push op-equal
            op-if
                paid-transfer-owner paid-transfer-sale
            op-else
                confirmation-owner-context
                0 1 lifecycle-intent-field bytes-hex 03 bsv-push op-equal
                op-if confirmation-release op-else confirmation-advance op-endif
            op-endif
        op-else
            incremental-pair-inputs
            op-over op-size 45 bsv-num op-numequal op-nip
            op-if incremental-settle op-else incremental-bid op-endif
        op-endif
    op-endif
    op-2drop op-drop op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;
