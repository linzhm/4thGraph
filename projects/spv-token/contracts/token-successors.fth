REQUIRE stdlib/wallet/pels-binding.fth
REQUIRE stdlib/wallet/pels-successor.fth

bytes-param: policy-digest 32 ;

: token-owner ( script -- script )
    ( Runtime: state -- owner key. )
    33 bsv-num op-split op-drop
;

: token-units ( script -- script )
    ( Runtime: state -- positive units bounded by the fixture's supply. )
    op-size 34 bsv-num op-numequalverify
    33 bsv-num op-split op-swap op-1 op-split op-drop
    op-bin2num op-2 op-4 op-within op-verify
    op-bin2num op-dup op-1 71 bsv-num op-within op-verify
;

: token-txout ( script -- script )
    ( Runtime: state satoshis-le64 scriptCode -- serialized output. )
    op-rot bytes-hex 22 bsv-push op-swap op-cat
    bytes-hex ab bsv-push op-cat op-swap op-cat
    op-size pels-script-size op-swap op-cat op-cat
;

: token-recipient-output ( script -- script )
    ( Runtime: recipient current previous-sats change code -- same values and serialized recipient. )
    op-4 op-pick op-3 op-pick
    100 bsv-num op-sub
    op-3 op-pick op-if 1200 bsv-num op-sub op-endif
    op-dup op-0 op-greaterthan op-verify op-8 op-num2bin
    op-2 op-pick token-txout
;

: token-ordered-outputs ( script -- script )
    ( Runtime: recipient current previous-sats change code -- same values and ordered outputs. )
    token-recipient-output
    op-2 op-pick op-if
        op-4 op-pick token-owner op-3 op-pick op-1 op-num2bin op-cat
        1200 bsv-num op-8 op-num2bin op-3 op-pick token-txout op-cat
    op-endif
;

: continuing-token-code ( -- script )
    ( After CODESEPARATOR the stack is [signature profile recipient preimage current]. )
    bsv-empty op-depth 5 bsv-num op-numequalverify
    op-3 op-roll policy-digest bsv-push op-equalverify
    op-swap op-dup op-hash256 pels-bind-digest op-drop
    op-over token-owner op-toaltstack
    ( Runtime: signature recipient current last-amount | alt: owner hashOutputs scriptCode. )
    pels-read-output-context
    op-over token-units op-3 op-pick token-units op-sub
    op-dup op-0 op-greaterthanorequal op-verify
    op-fromaltstack token-ordered-outputs op-hash256 op-fromaltstack op-equalverify
    op-2drop op-2drop op-drop
    op-dup op-size op-1sub op-split op-nip bytes-hex 41 bsv-push op-equalverify
    op-fromaltstack op-checksig
;
