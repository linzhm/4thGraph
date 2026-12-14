REQUIRE auction-five-v4.fth
REQUIRE buyout-five-v5.fth

( Isolated 6400 sat OPEN. Replace just slot 5 by the locked 100 sat share. )
: share-auction ( script -- script )
    0 1 state-field bytes-hex 02 bsv-push op-equal
    op-if
        op-swap op-toaltstack weighted-context weighted-open-inputs
        op-over op-size 104 bsv-num op-numequalverify op-drop
        op-over 60 4 take-field exit-height-number op-drop
        op-over 52 8 take-field positive-satoshis 6400 bsv-num op-numequalverify
        op-over 0 20 take-field op-2 op-pick 52 8 take-field op-cat op-sha256
        op-2 op-pick 52 8 take-field op-cat op-2 op-pick 64 40 take-field op-equalverify
        exit-domain bsv-push 68 36 preimage-field op-cat
        op-2 op-pick 60 4 take-field op-cat op-sha256
        op-2 op-pick 0 104 take-field op-cat
        bytes-hex 0100000000000000 bsv-push op-swap weighted-pair-outputs
        op-0 6400 bsv-num buyout-distribute
        100 bsv-num op-sub op-swap locked-share bsv-push op-cat op-swap
        op-8 op-num2bin payout-hash bsv-push settlement-p2pkh-output op-cat
        op-hash256 12 32 trailer-field op-equalverify
        op-2drop op-drop op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
    op-else direct-fixed-delivery op-endif
;
