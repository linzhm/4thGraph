REQUIRE token-proof-successors.fth

: token-burn-satoshis ( script -- script )
    ( Runtime: previous-satoshis -- refund or change amount, encoded LE64. )
    100 bsv-num op-sub op-dup op-0 op-greaterthan op-verify op-8 op-num2bin
;

: token-burn-assert-outputs ( script -- script )
    ( Runtime: signature burn-units-byte current previous-satoshis -- signature. )
    op-2 op-pick op-bin2num op-dup op-1 71 bsv-num op-within op-verify
    op-2 op-pick token-units op-over op-sub
    op-dup op-0 op-greaterthanorequal op-verify
    op-fromaltstack
    ( The top five runtime items are current previous-satoshis burned remainder code. )
    op-over op-if
        op-4 op-pick token-owner op-2 op-pick op-1 op-num2bin op-cat
        op-4 op-pick token-burn-satoshis op-2 op-pick token-txout
    op-else
        op-3 op-pick token-burn-satoshis bytes-hex 2321 bsv-push op-cat
        op-5 op-pick token-owner op-cat bytes-hex ac bsv-push op-cat
    op-endif
    ( Append a zero-satoshi OP_0 OP_RETURN output: domain, policy, one burned-units byte. )
    op-3 op-pick op-1 op-num2bin
    bytes-hex 00000000000000003c006a3934746847726170682f64656d6f37302f6275726e2f763100 bsv-push
    policy-digest bsv-push op-cat op-swap op-cat op-cat
    op-hash256 op-fromaltstack op-equalverify
    op-2drop op-2drop op-2drop
;

: continuing-proof-burn-token ( -- script )
    bsv-empty token-proof-context
    op-2 op-pick op-size op-nip op-1 op-numequal op-if
        token-burn-assert-outputs
    op-else
        token-proof-assert-transfer
    op-endif
    token-proof-holder-check
;
