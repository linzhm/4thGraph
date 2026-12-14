REQUIRE buyout-five-v5.fth

( v6 fixture. 06 listing or 07 first leader, followed by start LE8 and gate LE4. )
: mixed-output ( script -- script )
    bytes-hex 4c8d bsv-push op-swap op-cat bytes-hex ab bsv-push op-cat script-code op-cat
    op-size pels-script-size op-swap op-cat credential-amount bsv-push op-swap op-cat
;

: mixed-list ( script -- script )
    lifecycle-owner
    1 8 lifecycle-intent-field positive-satoshis
    op-dup direct-max-quote bsv-num op-lessthanorequal op-verify
    op-2 op-pick 9 8 take-field positive-satoshis
    op-dup 5 bsv-num op-greaterthan op-verify
    op-dup 15 bsv-num op-add 16 bsv-num op-div op-add op-greaterthanorequal op-verify
    17 4 lifecycle-intent-field exit-height-number op-drop
    bytes-hex 06 bsv-push op-over 1 88 take-field op-cat
    op-2 op-pick 1 8 take-field op-cat op-over 97 32 take-field op-cat
    op-2 op-pick 9 12 take-field op-cat mixed-output
;

( Consume pubkey + ALL signature and leave the authenticated buyer hash. )
: mixed-key ( script -- script )
    33 bsv-num op-split
    op-dup op-size op-1 op-sub op-split op-nip bytes-hex 41 bsv-push op-equalverify
    op-over op-checksigverify op-hash160
    op-dup op-2 op-pick 33 20 take-field op-equal op-not op-verify
;

: mixed-bid ( script -- script )
    op-over op-1 op-split op-nip mixed-key
    bytes-hex 07 bsv-push op-2 op-pick 1 32 take-field op-cat op-swap op-cat
    op-over 53 32 take-field op-cat
    op-over 85 4 take-field confirmation-credits direct-renewal-credits bsv-num op-add
    op-dup 100000000 bsv-num op-lessthanorequal op-verify op-4 op-num2bin op-cat
    op-over 89 52 take-field op-cat mixed-output
    op-0 op-2 op-pick 129 8 take-field positive-satoshis buyout-distribute
    op-8 op-num2bin op-2 op-pick 33 20 take-field settlement-p2pkh-output op-cat
    0 buyout-occupancy 1 buyout-occupancy 2 buyout-occupancy 3 buyout-occupancy 4 buyout-occupancy
;

: mixed-deliver ( script -- script )
    bytes-hex 03 bsv-push op-2 op-pick 1 32 take-field op-cat op-swap op-cat
    op-over 53 36 take-field op-cat bytes-hex 0000000000000000 bsv-push op-cat
    op-over 97 32 take-field op-cat script-code split-serialize-lease
;

: mixed-take ( script -- script )
    op-over mixed-key mixed-deliver
    ( Compensation to the only outstanding leader. No escrow. )
    op-over 129 8 take-field op-2 op-pick 33 20 take-field settlement-p2pkh-output op-cat
    op-over 129 8 take-field positive-satoshis op-2 op-pick 89 8 take-field positive-satoshis
    buyout-distribute
    ( The only prior bidder receives the full remaining weighted reward. )
    op-dup op-0 op-numequal op-if op-drop op-else
        op-8 op-num2bin op-2 op-pick 33 20 take-field settlement-p2pkh-output op-cat
    op-endif
;

: mixed-settle ( script -- script )
    confirmation-lease-inputs
    137 4 state-field exit-height-number op-1 op-sub
    44 4 trailer-field exit-uint op-numequalverify
    8 4 trailer-field bytes-hex feffffff bsv-push op-equalverify
    33 20 state-field mixed-deliver
;

: mixed-end ( script -- script )
    op-hash256 12 32 trailer-field op-equalverify
;

: lease-mixed-v6 ( script -- script )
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
            0 1 lifecycle-intent-field op-dup bytes-hex 00 bsv-push op-equal
            op-swap bytes-hex 02 bsv-push op-equal op-boolor op-verify
            lifecycle-owner split-credit-advance
        op-endif
    op-else
        op-size 141 bsv-num op-numequalverify
        0 1 state-field bytes-hex 06 bsv-push op-equal
        op-if
            confirmation-owner-funding
            0 1 lifecycle-intent-field bytes-hex 01 bsv-push op-equal
            op-if mixed-bid mixed-end op-else buyout-only op-endif
        op-else
            0 1 state-field bytes-hex 07 bsv-push op-equalverify
            lifecycle-empty-payload op-if mixed-settle op-else confirmation-owner-funding mixed-take op-endif
            mixed-end
        op-endif
    op-endif
    split-bind-lease
;
