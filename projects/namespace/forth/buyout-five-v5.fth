REQUIRE direct-fixed-experiment/direct_split_credit_lease.fth

( Role 05 retains the Lease fields and stores the signed price in bytes 89..96. )
: listing-only ( script -- script )
    lifecycle-owner
    1 8 lifecycle-intent-field positive-satoshis
    op-dup 5 bsv-num op-greaterthan op-verify direct-max-quote bsv-num op-lessthanorequal op-verify
    bytes-hex 05 bsv-push op-over 1 88 take-field op-cat
    op-2 op-pick 1 8 take-field op-cat op-over 97 32 take-field op-cat
    script-code split-serialize-lease op-hash256 12 32 trailer-field op-equalverify
;

( money.yes fixture: root, m, mo, mon, mone. )
: buyout-distribute ( script -- script )
    op-rot op-over op-3 op-pick op-sub
    op-0 weighted-next-prefix op-1 weighted-next-prefix op-2 weighted-next-prefix
    op-3 weighted-next-prefix op-4 weighted-next-prefix
    op-2swap op-2drop
;

: buyout-occupancy ( script cell -- script )
    swap 400 bsv-num op-8 op-num2bin weighted-prefix-payees bsv-push
    swap 20 * 20 take-field settlement-p2pkh-output op-cat
;

: buyout-only ( script -- script )
    op-over op-size 33 bsv-num op-greaterthan op-verify
    33 bsv-num op-split
    op-dup op-size op-1 op-sub op-split op-nip bytes-hex 41 bsv-push op-equalverify
    op-over op-checksigverify op-hash160
    op-dup op-2 op-pick 33 20 take-field op-equal op-not op-verify
    bytes-hex 03 bsv-push op-2 op-pick 1 32 take-field op-cat op-swap op-cat
    op-over 53 32 take-field op-cat
    op-over 85 4 take-field confirmation-credits direct-renewal-credits bsv-num op-add
    op-dup 100000000 bsv-num op-lessthanorequal op-verify op-4 op-num2bin op-cat
    bytes-hex 0000000000000000 bsv-push op-cat op-over 97 32 take-field op-cat
    script-code split-serialize-lease
    op-0 op-2 op-pick 89 8 take-field positive-satoshis buyout-distribute
    op-8 op-num2bin op-2 op-pick 33 20 take-field settlement-p2pkh-output op-cat
    0 buyout-occupancy 1 buyout-occupancy 2 buyout-occupancy 3 buyout-occupancy 4 buyout-occupancy
    op-hash256 12 32 trailer-field op-equalverify
;

: lease-buyout-v5 ( script -- script )
    op-swap op-toaltstack op-depth op-3 op-numequalverify
    op-size 129 bsv-num op-numequalverify
    op-2 op-pick op-size 36 bsv-num op-numequalverify op-drop
    0 4 preimage-field bytes-hex 02000000 bsv-push op-equalverify
    48 4 trailer-field bytes-hex 41000000 bsv-push op-equalverify
    confirmation-owner-funding
    0 1 state-field bytes-hex 05 bsv-push op-equal
    op-if buyout-only
    op-else
        0 1 state-field bytes-hex 03 bsv-push op-equalverify
        89 8 state-field bytes-hex 0000000000000000 bsv-push op-equalverify
        85 4 state-field confirmation-credits op-drop
        0 1 lifecycle-intent-field bytes-hex 05 bsv-push op-equal
        op-if listing-only
        op-else
            0 1 lifecycle-intent-field op-dup bytes-hex 00 bsv-push op-equal
            op-swap bytes-hex 02 bsv-push op-equal op-boolor op-verify
            lifecycle-owner split-credit-advance
        op-endif
    op-endif
    split-bind-lease
;
