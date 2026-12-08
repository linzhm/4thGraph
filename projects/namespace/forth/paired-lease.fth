REQUIRE paired.fth

( SETTLE creates the committed PELS Lease and pays the issuer in the same spend. )
bytes-param: lease-code-hash 32 ;

: lease-control-output ( script -- script )
    1 84 state-field expiry-height bsv-push op-cat
    bytes-hex 4c58 bsv-push op-swap op-cat bytes-hex ab bsv-push op-cat
    op-2 op-pick op-cat op-size pels-script-size op-swap op-cat
    lease-amount bsv-push op-swap op-cat
;

: settle-to-lease ( script -- script )
    ( Runtime: funding next state, where next is the committed Lease code. )
    op-over op-sha256 lease-code-hash bsv-push op-equalverify
    44 4 trailer-field close-height bsv-push op-equalverify
    8 4 trailer-field bytes-hex feffffff bsv-push op-equalverify
    lease-control-output op-swap settlement-payout-output
    op-rot op-swap op-cat op-hash256 12 32 trailer-field op-equalverify
;

: paired-lease ( script -- script )
    op-depth op-4 op-numequalverify op-swap op-toaltstack
    check-pair
    op-2 op-pick op-size op-nip op-0 op-numequal
    op-if settle-to-lease op-else bid-pair op-endif
    op-2drop op-drop op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;
