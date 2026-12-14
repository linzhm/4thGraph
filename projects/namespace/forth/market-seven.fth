REQUIRE mixed-six.fth

( Role 07 appends the signed seller hash after the gate. Only role 05 supports CANCEL. )
: market-bid ( script -- script )
    op-over op-1 op-split op-nip mixed-key
    bytes-hex 07 bsv-push op-2 op-pick 1 32 take-field op-cat op-swap op-cat
    op-over 53 32 take-field op-cat
    op-over 85 4 take-field confirmation-credits direct-renewal-credits bsv-num op-add
    op-dup 100000000 bsv-num op-lessthanorequal op-verify op-4 op-num2bin op-cat
    op-over 89 52 take-field op-cat
    op-over 33 20 take-field op-cat
    bytes-hex 4ca1 bsv-push op-swap op-cat bytes-hex ab bsv-push op-cat script-code op-cat
    op-size pels-script-size op-swap op-cat credential-amount bsv-push op-swap op-cat
    op-0 op-2 op-pick 129 8 take-field positive-satoshis buyout-distribute
    op-8 op-num2bin op-2 op-pick 33 20 take-field settlement-p2pkh-output op-cat
    0 buyout-occupancy 1 buyout-occupancy 2 buyout-occupancy 3 buyout-occupancy 4 buyout-occupancy
;

: market-take ( script -- script )
    op-over mixed-key mixed-deliver
    ( Compensation to the only outstanding leader. No escrow. )
    op-over 129 8 take-field op-2 op-pick 33 20 take-field settlement-p2pkh-output op-cat
    op-over 129 8 take-field positive-satoshis op-2 op-pick 89 8 take-field positive-satoshis
    buyout-distribute
    ( Pay the remaining net to the original seller. )
    op-dup op-0 op-numequal op-if op-drop op-else
        op-8 op-num2bin op-2 op-pick 141 20 take-field settlement-p2pkh-output op-cat
    op-endif
;

: lease-market-v7 ( script -- script )
    op-swap op-toaltstack op-depth op-3 op-numequalverify
    op-2 op-pick op-size 36 bsv-num op-numequalverify op-drop
    0 4 preimage-field bytes-hex 02000000 bsv-push op-equalverify
    48 4 trailer-field bytes-hex 41000000 bsv-push op-equalverify
    0 1 state-field bytes-hex 03 bsv-push op-equal
    op-if
        op-size 129 bsv-num op-numequalverify confirmation-owner-funding
        89 8 state-field bytes-hex 0000000000000000 bsv-push op-equalverify
        85 4 state-field confirmation-credits op-drop
        0 1 lifecycle-intent-field bytes-hex 06 bsv-push op-equal
        op-if mixed-list mixed-end
        op-else
            0 1 lifecycle-intent-field bytes-hex 05 bsv-push op-equal
            op-if listing-only op-else
            0 1 lifecycle-intent-field op-dup bytes-hex 00 bsv-push op-equal
            op-swap bytes-hex 02 bsv-push op-equal op-boolor op-verify
            lifecycle-owner split-credit-advance op-endif
        op-endif
    op-else
        0 1 state-field bytes-hex 05 bsv-push op-equal
        op-if
            op-size 129 bsv-num op-numequalverify confirmation-owner-funding
            0 1 lifecycle-intent-field bytes-hex 08 bsv-push op-equal
            op-if lifecycle-owner 33 20 state-field mixed-deliver mixed-end
            op-else buyout-only op-endif
        op-else
        0 1 state-field bytes-hex 06 bsv-push op-equal
        op-if
            op-size 141 bsv-num op-numequalverify confirmation-owner-funding
            0 1 lifecycle-intent-field bytes-hex 08 bsv-push op-equal op-not op-verify
            0 1 lifecycle-intent-field bytes-hex 01 bsv-push op-equal
            op-if market-bid mixed-end op-else buyout-only op-endif
        op-else
            0 1 state-field bytes-hex 07 bsv-push op-equalverify
            op-size 161 bsv-num op-numequalverify
            lifecycle-empty-payload op-if mixed-settle op-else
                confirmation-owner-funding
                0 1 lifecycle-intent-field bytes-hex 08 bsv-push op-equal op-not op-verify
                market-take
            op-endif
            mixed-end
        op-endif
    op-endif
    op-endif
    split-bind-lease
;
