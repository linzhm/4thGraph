( Fixture: the parent auction word authenticates the preimage and paired inputs. )
( Runtime input for settle-pair: funding next state, with preimage atop the altstack. )

: settlement-p2pkh-output ( script -- script )
    ( Runtime: amount-LE8 HASH160 -- serialized P2PKH output. )
    bytes-hex 1976a914 bsv-push op-swap op-cat
    bytes-hex 88ac bsv-push op-cat op-cat
;

: settlement-lease-output ( script -- script )
    33 20 state-field lease-amount bsv-push op-swap settlement-p2pkh-output
;

: settlement-payout-output ( script -- script )
    85 8 state-field payout-hash bsv-push settlement-p2pkh-output
;

: settlement-marker-output ( script -- script )
    ( Runtime: state -- state serialized metadata output. )
    1 32 state-field op-swap 53 32 state-field
    op-rot op-swap op-cat expiry-height bsv-push op-cat
    ( 0 LE8, CompactSize 76, OP_FALSE OP_RETURN PUSH73, YNSP version 1. )
    bytes-hex 00000000000000004c006a49594e535001 bsv-push op-swap op-cat
;

: settle-pair ( script -- script )
    ( Require empty BID fields and use the node's earliest-confirmation locktime rule. )
    op-over op-size op-0 op-numequalverify op-drop
    op-2 op-pick op-size op-0 op-numequalverify op-drop
    44 4 trailer-field close-height bsv-push op-equalverify
    8 4 trailer-field bytes-hex feffffff bsv-push op-equalverify
    settlement-lease-output op-swap settlement-payout-output
    ( Runtime: funding next lease-output state payout-output. )
    op-rot op-swap op-cat op-swap settlement-marker-output
    ( Runtime: funding next lease-and-payout state marker. )
    op-rot op-swap op-cat op-hash256 12 32 trailer-field op-equalverify
;
