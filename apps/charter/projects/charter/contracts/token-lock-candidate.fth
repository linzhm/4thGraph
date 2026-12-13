REQUIRE stdlib/wallet/pels-binding.fth
REQUIRE stdlib/wallet/pels-successor.fth

bytes-param: transition-commitment 32 ;
bytes-param: owner-key 33 ;
bytes-param: previous-amount 8 ;

: candidate-token-lock ( -- script )
    ( Witness stack: holder signature, candidate profile digest, ForkID ALL preimage. )
    bsv-empty op-depth op-3 op-numequalverify
    pels-assert-one-input
    op-dup op-size 52 bsv-num op-sub op-split op-nip
    pels-assert-all
    op-dup op-8 op-split op-drop previous-amount bsv-push op-equalverify
    pels-save-output-hash op-drop
    ( Bind the preimage that supplied the output hash to the executing input. )
    op-hash256 pels-bind-digest op-drop
    ( Check the compiled commitment to the profile and entire output vector. )
    op-fromaltstack op-cat op-hash256 transition-commitment bsv-push op-equalverify
    ( Independently require the current holder's ordinary ForkID ALL signature. )
    op-dup op-size op-1sub op-split op-nip bytes-hex 41 bsv-push op-equalverify
    owner-key bsv-push op-checksig
;
