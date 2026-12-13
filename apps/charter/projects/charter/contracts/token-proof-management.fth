REQUIRE token-proof-burns.fth

bytes-param: manager-key 33 ;

: token-frozen-units ( script -- script )
    ( Runtime: frozen state -- negative units. )
    op-size 34 bsv-num op-numequalverify
    33 bsv-num op-split op-nip op-bin2num
    op-dup -70 bsv-num op-0 op-within op-verify
;

: token-management-outputs ( script -- script )
    ( Runtime: signature action current previous-satoshis -- signature. )
    op-2 op-pick bytes-hex 465a bsv-push op-equal op-if
        op-over token-units
    op-else
        op-2 op-pick bytes-hex 5546 bsv-push op-equalverify
        op-over token-frozen-units
    op-endif
    ( Preserve the owner and magnitude. Flip only the sign bit. )
    op-negate op-2 op-pick token-owner op-swap op-1 op-num2bin op-cat
    op-swap token-burn-satoshis op-fromaltstack token-txout
    op-hash256 op-fromaltstack op-equalverify
    op-2drop
;

: token-managed-action ( script -- script )
    op-2 op-pick op-size op-nip op-2 op-numequal op-if
        token-management-outputs
        op-fromaltstack op-drop manager-key bsv-push op-toaltstack
    op-else
        op-2 op-pick op-size op-nip op-1 op-numequal op-if
            token-burn-assert-outputs
        op-else
            token-proof-assert-transfer
        op-endif
    op-endif
    token-proof-holder-check
;

: continuing-proof-managed-token ( -- script )
    bsv-empty token-proof-context token-managed-action
;
