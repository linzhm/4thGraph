REQUIRE poker-spend.fth
REQUIRE flop-output-description.fth

bytes-param: flop-prepared-state-hash 32 ;
bytes-param: flop-prepare-amount-sequence 12 ;

bsv-effect: flop-template-output-guard -- script ;
: flop-template-output-guard
    ( The expected hashOutputs is computed before CODESEPARATOR. )
    bsv-empty op-over poker-preimage-check op-0 op-0 poker-check-game-and-fee op-2drop
    op-size 52 bsv-num op-sub op-split op-nip pels-assert-all
    op-dup 44 4 poker-read-bytes bytes-hex 00000000 bsv-push op-equalverify
    op-dup 0 12 poker-read-bytes flop-prepare-amount-sequence bsv-push op-equalverify
    pels-save-output-hash op-drop op-fromaltstack op-fromaltstack op-equalverify op-1 ;

bsv-effect: flop-template-preparer -- script ;
: flop-template-preparer
    ( preimage fee-outpoint verified-state output-description )
    bsv-empty op-depth op-4 op-numequalverify
    op-over op-size 100 bsv-num op-numequalverify op-sha256
    flop-prepared-state-hash bsv-push op-equalverify
    flop-expand-output-description flop-write-prepared-state op-hash256 op-toaltstack
    op-codeseparator flop-template-output-guard bsv-cat-code ;
