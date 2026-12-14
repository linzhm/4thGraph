REQUIRE stdlib/wallet/pels-binding.fth
REQUIRE stdlib/wallet/pels-successor.fth

( Standalone test only. This checks public input binding, never a proof. )
bytes-param: history-context 32 ;
bytes-param: history-reserve 8 ;

: history-input ( script -- script )
    ( Runtime: statement preimage state -- true. State is pushed by the lock. )
    op-depth op-3 op-numequalverify
    op-size 129 bsv-num op-numequalverify
    op-swap op-dup op-hash256 pels-bind-digest op-drop
    op-dup 68 bsv-num op-split op-nip 36 bsv-num op-split op-drop
    history-context bsv-push op-swap op-cat op-toaltstack
    op-size 52 bsv-num op-sub op-split pels-assert-all
    op-8 op-split op-drop history-reserve bsv-push op-equalverify
    pels-read-script-code
    ( Reconstruct amount || CompactSize || PUSHDATA1 state CODESEPARATOR code. )
    op-swap bytes-hex 4c81 bsv-push op-swap op-cat
    bytes-hex ab bsv-push op-cat op-swap op-cat
    op-size pels-script-size op-swap op-cat
    history-reserve bsv-push op-swap op-cat op-hash256
    op-fromaltstack op-swap op-cat op-equal
;
