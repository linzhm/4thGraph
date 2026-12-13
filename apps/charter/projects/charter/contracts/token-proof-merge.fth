REQUIRE token-proof-burns.fth

bytes-param: merge-verifier-script-field-sha256 32 ;

: token-assert-merge-verifier ( script -- script )
    ( Runtime: verifier outpoint serialized parent -- nothing. )
    op-dup op-hash256 bytes-hex 00000000 bsv-push op-cat op-2 op-pick op-equalverify op-nip
    5 bsv-num op-split op-swap bytes-hex 0200000001 bsv-push op-equalverify
    36 bsv-num op-split op-nip
    14 bsv-num op-split op-swap bytes-hex 00ffffffff01e803000000000000 bsv-push op-equalverify
    op-size op-4 op-sub op-split bytes-hex 00000000 bsv-push op-equalverify
    op-sha256 merge-verifier-script-field-sha256 bsv-push op-equalverify
;

: token-merge-skip-input ( script -- script )
    ( Runtime: serialized input and remainder -- remainder after that input. )
    36 bsv-num op-split op-nip op-1 op-split op-swap bytes-hex 00 bsv-push op-cat op-bin2num
    op-dup 253 bsv-num op-lessthan op-not op-if
        op-dup 253 bsv-num op-numequal op-if
            op-drop op-2
        op-else
            254 bsv-num op-numequalverify op-4
        op-endif
        op-split op-swap bytes-hex 00 bsv-push op-cat op-bin2num
    op-endif
    op-4 op-add op-split op-nip
;

: token-merge-read-parent ( script -- script )
    ( Runtime: raw no-change payment code -- authenticated parent state and satoshis. )
    op-swap op-5 op-split op-swap bytes-hex 0200000002 bsv-push op-equalverify
    token-merge-skip-input token-merge-skip-input
    op-1 op-split op-swap bytes-hex 01 bsv-push op-equalverify
    op-8 op-split op-size op-4 op-sub op-split bytes-hex 00000000 bsv-push op-equalverify
    op-2 op-pick op-size op-nip 36 bsv-num op-add pels-script-size
    op-dup op-toaltstack op-size op-nip op-split op-swap op-fromaltstack op-equalverify
    36 bsv-num op-split op-3 op-roll op-equalverify
    op-1 op-split op-swap bytes-hex 22 bsv-push op-equalverify
    34 bsv-num op-split bytes-hex ab bsv-push op-equalverify
    op-swap op-bin2num
;

: token-merge-context ( script -- script )
    ( Runtime: sig policy recipient other-parent side funding prevouts preimage current. )
    op-7 op-roll policy-digest bsv-push op-equalverify
    op-swap op-dup op-hash256 pels-bind-digest op-drop
    op-over token-owner op-toaltstack

    op-dup op-4 op-split op-nip 32 bsv-num op-split op-drop
    op-3 op-pick op-size 108 bsv-num op-numequalverify op-hash256 op-equalverify
    op-4 op-pick op-bin2num op-0 op-2 op-within op-verify
    op-2 op-pick 72 bsv-num op-split op-5 op-pick token-assert-merge-verifier
    36 bsv-num op-split op-2dup op-equal op-not op-verify
    op-6 op-pick op-bin2num op-0 op-numequal op-if op-swap op-endif
    op-2 op-pick 68 bsv-num op-split op-nip 36 bsv-num op-split op-drop op-equalverify
    op-6 op-pick op-hash256 bytes-hex 00000000 bsv-push op-cat op-equalverify

    op-2 op-roll op-drop op-2 op-roll op-drop
    token-read-two-input-context
    op-fromaltstack op-4 op-pick op-over token-merge-read-parent
    op-6 op-roll op-drop
    ( Runtime: sig recipient side current own-satoshis code other other-satoshis. )
;

: token-merge-assert-outputs ( script -- script )
    ( Runtime: sig recipient side current own-satoshis code other other-satoshis -- sig. )
    op-4 op-pick token-units op-2 op-pick token-units op-add
    op-dup 71 bsv-num op-lessthan op-verify
    op-7 op-pick token-units op-sub op-dup op-0 op-greaterthanorequal op-verify
    op-6 op-pick op-bin2num op-if op-2 op-pick op-else op-5 op-pick op-endif
    ( Deduct 400 here and the regular 100 in token-ordered-outputs. )
    op-2 op-pick op-6 op-pick op-add 400 bsv-num op-sub
    ( Add recipient, first input state, total satoshis, change and code to the top. )
    op-9 op-pick op-2 op-pick op-2 op-pick op-5 op-pick op-9 op-pick
    token-ordered-outputs op-hash256 op-fromaltstack op-equalverify
    op-2drop op-2drop op-2drop op-2drop op-2drop op-2drop op-2drop op-drop
;

: continuing-proof-merge-token ( -- script )
    bsv-empty op-depth op-9 op-numequal op-if
        token-merge-context token-merge-assert-outputs
    op-else
        token-proof-context
        op-2 op-pick op-size op-nip op-1 op-numequal op-if
            token-burn-assert-outputs
        op-else
            token-proof-assert-transfer
        op-endif
    op-endif
    token-proof-holder-check
;
