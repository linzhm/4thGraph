REQUIRE preflop-lock.fth

bytes-param: showdown-stacks 24 ;
bytes-param: showdown-matched 16 ;
bytes-param: showdown-order 24 ;
bytes-param: showdown-outputs 75 ;

: showdown-value ( script bytes cell -- script ) { code values index }
    code values index 8 * 8 bytes-slice bsv-num-be ;

: showdown-pay ( script cell -- script ) { code seat }
    code op-8 op-num2bin bytes-hex 19 bsv-push op-cat
    showdown-outputs seat 25 * 25 bytes-slice bsv-push op-cat ;

: compare-showdown ( script -- script )
    ( The locked public showdown ranking is A > B > C. A is eligible for the main pot. )
    showdown-order 0 showdown-value showdown-order 1 showdown-value op-greaterthan op-verify
    showdown-order 1 showdown-value showdown-order 2 showdown-value op-greaterthan op-verify
    showdown-matched 1 showdown-value showdown-matched 0 showdown-value op-greaterthan op-verify ;

: payouts-from-side-pot ( script -- script )
    ( A receives the main pot. B and C contest their matched excess. )
    showdown-matched 0 showdown-value op-3 op-mul
    showdown-stacks 0 showdown-value showdown-matched 0 showdown-value op-sub op-add 0 showdown-pay
    showdown-matched 1 showdown-value showdown-matched 0 showdown-value op-sub op-2 op-mul
    showdown-stacks 1 showdown-value showdown-matched 1 showdown-value op-sub op-add 1 showdown-pay op-cat
    showdown-stacks 2 showdown-value showdown-matched 1 showdown-value op-sub 2 showdown-pay op-cat
    op-hash256 ;

bsv-effect: side-pot-settlement -- script ;
: side-pot-settlement
    ( preimage fee-outpoint -> success. The actual transaction must contain all three exact payouts. )
    bsv-empty op-depth op-2 op-numequalverify
    op-over poker-preimage-check op-0 op-0 poker-check-game-and-fee op-2drop
    compare-showdown payouts-from-side-pot
    op-swap op-size 52 bsv-num op-sub op-split op-nip pels-assert-all
    op-dup 44 4 poker-read-bytes bytes-hex 00000000 bsv-push op-equalverify
    op-dup 0 12 poker-read-bytes preflop-amount-sequence bsv-push op-equalverify
    pels-save-output-hash op-drop op-fromaltstack op-equalverify op-1 ;
