REQUIRE transfer-eight.fth

( Role 07 payload 01, new quote LE8, compressed key and ALL signature. )
: market-raise ( script -- script )
    1 8 lifecycle-intent-field positive-satoshis
    op-dup op-2 op-pick 89 8 take-field positive-satoshis op-lessthan op-verify
    op-over 129 8 take-field positive-satoshis
    op-dup 15 bsv-num op-add 16 bsv-num op-div op-add op-greaterthanorequal op-verify
    op-over 9 bsv-num op-split op-nip mixed-key
    op-over 0 33 take-field op-swap op-cat
    op-over 53 76 take-field op-cat
    op-2 op-pick 1 8 take-field op-cat
    op-over 137 24 take-field op-cat
    bytes-hex 4ca1 bsv-push op-swap op-cat bytes-hex ab bsv-push op-cat script-code op-cat
    op-size pels-script-size op-swap op-cat credential-amount bsv-push op-swap op-cat
    op-over 129 8 take-field op-2 op-pick 33 20 take-field settlement-p2pkh-output op-cat
    op-over 129 8 take-field positive-satoshis op-3 op-pick 1 8 take-field positive-satoshis
    buyout-distribute
    op-dup op-0 op-numequal op-if op-drop op-else
        op-8 op-num2bin op-2 op-pick 141 20 take-field settlement-p2pkh-output op-cat
    op-endif
;

: lease-raises-v9 ( script -- script )
    op-dup 0 1 take-field bytes-hex 07 bsv-push op-equal
    op-if
        op-2 op-pick op-size op-if 0 1 take-field bytes-hex 01 bsv-push op-equal
        op-else op-drop op-0 op-endif
    op-else op-0 op-endif
    op-if
        op-swap op-toaltstack op-depth op-3 op-numequalverify
        op-2 op-pick op-size 36 bsv-num op-numequalverify op-drop
        0 4 preimage-field bytes-hex 02000000 bsv-push op-equalverify
        48 4 trailer-field bytes-hex 41000000 bsv-push op-equalverify
        op-size 161 bsv-num op-numequalverify confirmation-owner-funding
        market-raise mixed-end split-bind-lease
    op-else lease-transfer-v8 op-endif
;
