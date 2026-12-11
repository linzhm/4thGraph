REQUIRE cash-payment.fth

\ Isolated transaction envelope for the experiment. All six seats must approve
\ the exact statement and successor via SIGHASH_ALL. No Poker proof verifier.
bytes-param: street-signers 198 ;
bytes-param: street-initial-hash 32 ;
bytes-param: street-payee 25 ;
bytes-param: street-value-le 8 ;

: street-batch-signatures ( script -- script )
    6 0 do
        i script-pick-depth op-size op-1sub op-split op-nip
        bytes-hex 41 bsv-push op-equalverify
    loop
    op-6 6 0 do street-signers i 33 * 33 bytes-slice bsv-push loop
    op-6 op-checkmultisigverify ;

bsv-effect: street-envelope -- script ;
: street-envelope
    ( Preimage, fee outpoint, statement, multisig dummy and six signatures. )
    bsv-empty op-depth 10 bsv-num op-numequalverify street-batch-signatures
    op-size 892 bsv-num op-numequalverify
    op-dup 0 36 poker-read-bytes op-3 op-pick 68 36 poker-read-bytes op-equalverify
    op-dup 52 184 poker-read-bytes op-sha256 street-initial-hash bsv-push op-equalverify
    op-sha256 street-value-le bytes-hex 3b20 bytes-cat bsv-push op-swap op-cat
    bytes-hex 75 street-payee bytes-cat bsv-push op-cat op-hash256 op-toaltstack
    street-value-le 0 cash-read-amount cash-output-context cash-assert-outputs ;
