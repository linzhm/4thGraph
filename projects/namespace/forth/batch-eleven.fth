( Local two-share shape only. No lineage verifier in this lock. )
REQUIRE raises-nine.fth

( Immutable identity is the first push in scriptCode, preserved by script-code. )
: named-lease ( script -- script )
    terminal-id bsv-push op-drop
    op-dup 0 1 take-field bytes-hex 03 bsv-push op-equal
    op-if op-2 op-pick 0 1 take-field bytes-hex 09 bsv-push op-equal
    op-else op-0 op-endif
    op-if
        op-swap op-toaltstack op-depth op-3 op-numequalverify
        op-size 129 bsv-num op-numequalverify
        0 4 preimage-field bytes-hex 02000000 bsv-push op-equalverify
        48 4 trailer-field bytes-hex 41000000 bsv-push op-equalverify
        op-2 op-pick op-size 108 bsv-num op-numequalverify
        68 36 preimage-field op-swap op-cat op-hash256 4 32 preimage-field op-equalverify
        100 4 preimage-field bytes-hex 00000000 bsv-push op-equalverify
        0 8 trailer-field credential-amount bsv-push op-equalverify
        lifecycle-owner
        op-dup script-code split-serialize-lease
        200 bsv-num op-8 op-num2bin op-2 op-pick 33 20 take-field settlement-p2pkh-output op-cat
        mixed-end split-bind-lease
    op-else
        ( Disjoint ordinary Lease spends. Bind exactly one sponsor before dispatch. )
        op-dup 0 1 take-field bytes-hex 03 bsv-push op-equal
        op-if
            op-swap op-toaltstack
            op-depth op-3 op-numequalverify
            op-2 op-pick op-size 36 bsv-num op-numequalverify
            68 36 preimage-field op-swap op-cat op-hash256 4 32 preimage-field op-equalverify
            op-fromaltstack op-swap
        op-endif
        lease-raises-v9
    op-endif
;
