REQUIRE paid_transfer.fth

bytes-param: rolling-attester-public 33 ;

: rolling-clock-signature ( script -- script )
    ( The signature is present only on the settlement path. )
    op-depth op-4 op-numequalverify
    op-3 op-roll
    op-size op-1 op-greaterthan op-verify
    op-dup op-size op-1 op-sub op-split op-nip bytes-hex c1 bsv-push op-equalverify
    rolling-attester-public bsv-push op-checksigverify
;

: rolling-settle ( script -- script )
    rolling-clock-signature
    op-over 0 1 take-field bytes-hex 01 bsv-push op-equalverify
    op-over 1 4 take-field exit-uint 1007 bsv-num op-add
    op-dup 500000000 bsv-num op-lessthan op-verify
    44 4 trailer-field exit-uint op-numequalverify
    8 4 trailer-field bytes-hex feffffff bsv-push op-equalverify

    1 84 state-field bytes-hex 03 bsv-push op-swap op-cat
    bytes-hex 140000000000000000000000 bsv-push op-cat lifecycle-reserve-output
    op-over 85 8 take-field payout-hash bsv-push settlement-p2pkh-output op-cat

    ( Append the zero-value YNSC output with its 43-byte script. )
    op-2 op-pick 1 36 take-field
    bytes-hex 00000000000000002b006a28594e5343 bsv-push op-swap op-cat op-cat
    op-hash256 12 32 trailer-field op-equalverify
;

: rolling-settlement ( script -- script )
    op-swap op-toaltstack exit-context
    0 1 state-field bytes-hex 02 bsv-push op-equal
    op-if
        op-depth op-3 op-numequalverify
        op-over 60 4 take-field paid-transfer-height-slot bsv-push op-equalverify
        lifecycle-open
    op-else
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
            exit-check-pair
            op-over op-size 37 bsv-num op-numequal op-nip
            op-if rolling-settle op-else op-depth op-3 op-numequalverify exit-bid op-endif
        op-endif
    op-endif
    op-2drop op-drop op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;
