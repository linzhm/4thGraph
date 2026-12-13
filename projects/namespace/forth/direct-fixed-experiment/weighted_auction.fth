REQUIRE incremental_auction.fth
REQUIRE auction_weights.fth

bytes-param: weighted-empty-root 40 ;
bytes-param: weighted-prefix-payees 120 ;
bytes-param: weighted-reward-suffix-hash 32 ;

( Auction pair extends 97-byte state by the current hash+sum descriptor. )
( OPEN payload: original64 || newRoot40 || siblings6400. )
( BID payload: original68 || newRoot40 || [oldLeaf8 || siblings6400 for C] || optional vault suffix. )

: weighted-context ( script -- script )
    0 1 state-field op-dup bytes-hex 00 bsv-push op-equal
    op-swap bytes-hex 01 bsv-push op-equal op-boolor
    op-if op-size 137 bsv-num op-numequalverify
    op-else exit-context op-endif
    op-2 op-pick op-size 36 bsv-num op-numequalverify op-drop
    0 4 preimage-field bytes-hex 02000000 bsv-push op-equalverify
    48 4 trailer-field bytes-hex 41000000 bsv-push op-equalverify
;

: weighted-validate-root ( script -- script )
    ( Runtime: funding payload state -- funding payload state. )
    0 1 state-field bytes-hex 02 bsv-push op-equal
    op-if
        op-over op-size 6504 bsv-num op-numequalverify op-drop
        weighted-empty-root bsv-push bytes-hex 0000000000000000 bsv-push
        op-3 op-pick 0 20 take-field exit-price-floor bsv-push
        op-5 op-pick 104 6400 take-field
    op-else
        97 40 state-field op-2 op-pick 108 8 take-field
        op-3 op-pick 0 20 take-field op-4 op-pick 52 8 take-field
        op-5 op-pick 116 6400 take-field
    op-endif
    auction-weights-update
    op-over 0 1 take-field bytes-hex 02 bsv-push op-equal
    op-if op-2 op-pick 64 40 take-field
    op-else op-2 op-pick 68 40 take-field op-endif
    op-equalverify
;

: weighted-pair-lock ( script -- script )
    bytes-hex 4c89 bsv-push op-swap op-cat bytes-hex ab bsv-push op-cat
    script-code op-cat op-size pels-script-size op-swap op-cat
;

: weighted-pair-outputs ( script -- script )
    ( Runtime: A amountLE8 next pair fields -- serialized C and A outputs. )
    op-dup bytes-hex 00 bsv-push op-swap op-cat weighted-pair-lock
    incremental-credential op-swap op-cat
    op-swap bytes-hex 01 bsv-push op-swap op-cat weighted-pair-lock
    op-2 op-roll op-swap op-cat op-cat
;

: weighted-prefix-share ( script -- script )
    ( Runtime: cumulative satoshis position -- slot allocation. )
    op-over 64 bsv-num op-mod op-lessthan op-swap 64 bsv-num op-div op-add
;

: weighted-next-prefix ( script -- script )
    ( Runtime: oldPaid newPaid outputs remainder position -- oldPaid newPaid outputs remainder. )
    op-4 op-pick op-over weighted-prefix-share
    op-4 op-pick op-2 op-pick weighted-prefix-share op-swap op-sub
    op-dup op-0 op-numequal
    op-if op-2drop
    op-else
        op-dup op-8 op-num2bin weighted-prefix-payees bsv-push
        op-3 op-pick 20 bsv-num op-mul op-split op-nip 20 bsv-num op-split op-drop
        settlement-p2pkh-output op-4 op-roll op-swap op-cat
        op-3 op-roll op-2 op-roll op-sub op-2 op-roll op-drop
    op-endif
;

: weighted-prefix-outputs ( script -- script )
    ( Runtime: outputs oldPaid newPaid -- outputs-with-prefixes remainder. )
    op-rot op-over op-3 op-pick op-sub
    op-0 weighted-next-prefix op-1 weighted-next-prefix op-2 weighted-next-prefix
    op-3 weighted-next-prefix op-4 weighted-next-prefix op-5 weighted-next-prefix
    op-2swap op-2drop
;

: weighted-open-inputs ( script -- script )
    op-depth op-3 op-numequalverify
    op-dup exit-free-state bsv-push op-equalverify
    100 4 preimage-field bytes-hex 00000000 bsv-push op-equalverify
    0 8 trailer-field credential-amount bsv-push op-equalverify
    68 36 preimage-field op-3 op-pick op-cat op-hash256 4 32 preimage-field op-equalverify
    44 4 trailer-field bytes-hex 00000000 bsv-push op-equalverify
;

: weighted-open-outputs ( script -- script )
    op-over 52 8 take-field exit-price-floor bsv-push op-equalverify
    exit-domain bsv-push 68 36 preimage-field op-cat
    op-2 op-pick 60 4 take-field op-cat op-sha256
    op-2 op-pick 0 104 take-field op-cat
    bytes-hex 0100000000000000 bsv-push op-swap weighted-pair-outputs
    op-0 exit-price-floor bsv-push positive-satoshis weighted-prefix-outputs
    op-dup op-0 op-numequal
    op-if op-drop
    op-else op-8 op-num2bin payout-hash bsv-push settlement-p2pkh-output op-cat op-endif
    op-hash256 12 32 trailer-field op-equalverify
;

: weighted-open ( script -- script )
    weighted-open-inputs
    op-over 60 4 take-field paid-transfer-height-slot bsv-push op-equalverify
    weighted-open-outputs
;

: weighted-suffix-offset ( script -- script )
    ( Runtime: state -- offset. Only C carries the membership proof. )
    0 1 take-field bytes-hex 00 bsv-push op-equal
    op-if 6516 bsv-num op-else 108 bsv-num op-endif
;

: weighted-reward-output ( script -- script )
    ( Runtime: funding payload state outputs remainder -- funding payload state outputs. )
    op-dup op-0 op-numequal
    op-if
        op-drop op-2 op-pick op-size op-nip op-2 op-pick weighted-suffix-offset op-numequalverify
    op-else
        op-8 op-num2bin op-2 op-pick 1 32 take-field 68 32 preimage-field op-cat op-sha256
        op-3 op-pick 97 40 take-field op-cat op-over op-cat
        op-3 op-pick 129 8 take-field op-cat bytes-hex 0000000000000000 bsv-push op-cat
        bytes-hex 4c60 bsv-push op-swap op-cat
        op-4 op-pick op-4 op-pick weighted-suffix-offset op-split op-nip
        op-dup op-sha256 weighted-reward-suffix-hash bsv-push op-equalverify op-cat
        op-size pels-script-size op-swap op-cat op-cat op-cat
    op-endif
;

: weighted-bid-outputs ( script -- script )
    op-depth op-3 op-numequalverify
    44 4 trailer-field bytes-hex 00000000 bsv-push op-equalverify
    op-over 60 8 take-field incremental-check-held
    85 8 state-field positive-satoshis op-2 op-pick 60 8 take-field exit-uint op-add
    op-dup 2100000000000000 bsv-num op-lessthanorequal op-verify
    op-2 op-pick 52 8 take-field positive-satoshis
    op-2dup 10 bsv-num op-mul op-swap 11 bsv-num op-mul op-greaterthanorequal op-verify
    op-over op-sub op-1 op-add op-8 op-num2bin
    op-over op-8 op-num2bin
    op-3 op-pick 1 32 take-field op-5 op-pick 0 52 take-field op-cat op-swap op-cat
    op-3 op-pick 93 4 take-field op-cat op-4 op-pick 68 40 take-field op-cat weighted-pair-outputs

    op-over op-8 op-num2bin op-3 op-pick 33 20 take-field settlement-p2pkh-output op-cat
    op-2 op-pick 85 8 take-field positive-satoshis op-2 op-roll
    weighted-prefix-outputs
;

: weighted-bid ( script -- script )
    weighted-bid-outputs weighted-reward-output op-hash256 12 32 trailer-field op-equalverify
;

: weighted-auction ( script -- script )
    op-swap op-toaltstack weighted-context
    0 1 state-field bytes-hex 02 bsv-push op-equal
    op-over 0 1 take-field bytes-hex 00 bsv-push op-equal
    op-3 op-pick op-size op-nip 45 bsv-num op-numnotequal op-booland op-boolor
    op-if weighted-validate-root op-endif
    0 1 state-field bytes-hex 02 bsv-push op-equal
    op-if weighted-open op-else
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
            op-if incremental-settle op-else weighted-bid op-endif
        op-endif
    op-endif
    op-2drop op-drop op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;
