REQUIRE weighted_auction.fth
REQUIRE direct_auction_weights.fth

( OPEN payload: original64 || newRoot40. )
( BID C payload: new leader20 || Zone32 || quoteLE8 || newRoot40 || updateOffsetLE2 || old rows. )
( BID A payload: new leader20 || Zone32 || quoteLE8 || newRoot40 || serialized participant outputs. )

: direct-open-root ( script -- script )
    op-over op-size 104 bsv-num op-numequalverify op-drop
    op-over 0 20 take-field exit-price-floor bsv-push op-cat op-sha256
    exit-price-floor bsv-push op-cat op-2 op-pick 64 40 take-field op-equalverify
;

: direct-bid-root ( script -- script )
    97 40 state-field op-2 op-pick 102 bsv-num op-split op-nip
    op-3 op-pick 0 20 take-field op-4 op-pick 52 8 take-field op-5 op-pick 100 2 take-field
    direct-update op-2 op-pick 60 40 take-field op-equalverify
;

: direct-bid-outputs ( script -- script )
    ( Runtime: funding payload state -- funding payload state outputs remainder. )
    op-depth op-3 op-numequalverify
    44 4 trailer-field bytes-hex 00000000 bsv-push op-equalverify
    bytes-hex 0000000000000000 bsv-push incremental-check-held
    85 8 state-field positive-satoshis op-2 op-pick 52 8 take-field positive-satoshis
    ( A positive whole-satoshi quote must be at least 17/16 of its predecessor. )
    op-2dup 16 bsv-num op-mul op-swap 17 bsv-num op-mul op-greaterthanorequal op-verify

    op-2 op-pick 1 32 take-field op-4 op-pick 0 60 take-field op-cat
    op-3 op-pick 93 4 take-field op-cat op-4 op-pick 60 40 take-field op-cat
    bytes-hex 0100000000000000 bsv-push op-swap weighted-pair-outputs
    op-2 op-pick op-8 op-num2bin op-4 op-pick 33 20 take-field settlement-p2pkh-output op-cat
    op-rot op-rot weighted-prefix-outputs
;

: direct-bid ( script -- script )
    0 1 state-field bytes-hex 00 bsv-push op-equal op-if direct-bid-root op-endif
    direct-bid-outputs
    op-2 op-pick 0 1 take-field bytes-hex 00 bsv-push op-equal
    op-if
        op-2 op-pick 97 40 take-field op-4 op-pick 102 bsv-num op-split op-nip direct-append-rewards
    op-else
        op-drop op-2 op-pick 100 bsv-num op-split op-nip op-cat
    op-endif
    op-hash256 12 32 trailer-field op-equalverify
;

: direct-auction ( script -- script )
    op-swap op-toaltstack weighted-context
    0 1 state-field bytes-hex 02 bsv-push op-equal
    op-if direct-open-root weighted-open op-else
        0 1 state-field bytes-hex 03 bsv-push op-equal
        op-if
            op-depth op-3 op-numequalverify
            0 1 lifecycle-intent-field bytes-hex 04 bsv-push op-equal
            op-if paid-transfer-owner paid-transfer-sale op-else
                confirmation-owner-context
                0 1 lifecycle-intent-field bytes-hex 03 bsv-push op-equal
                op-if confirmation-release op-else confirmation-advance op-endif
            op-endif
        op-else
            incremental-pair-inputs
            op-over op-size 45 bsv-num op-numequal op-nip
            op-if incremental-settle op-else direct-bid op-endif
        op-endif
    op-endif
    op-2drop op-drop op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;
