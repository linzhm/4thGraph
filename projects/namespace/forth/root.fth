REQUIRE stdlib/wallet/pels-binding.fth
REQUIRE stdlib/wallet/pels-successor.fth

( Fixed single-slot allocation fixture. )
bytes-param: root-amount 8 ;
bytes-param: credential-amount 8 ;
bytes-param: free-outputs 32 ;
bytes-param: round-domain 32 ;
bytes-param: pair-code-hash 32 ;
bytes-param: minimum-price 8 ;

: take-field ( script cell cell -- script )
    rot rot bsv-num op-split op-nip swap bsv-num op-split op-drop
;

: saved-preimage ( script -- script )
    op-fromaltstack op-dup op-toaltstack
;

: preimage-field ( script cell cell -- script )
    rot saved-preimage rot rot take-field
;

: trailer-field ( script cell cell -- script )
    rot saved-preimage op-size 52 bsv-num op-sub op-split op-nip rot rot take-field
;

: check-context ( script -- script )
    0 4 preimage-field bytes-hex 02000000 bsv-push op-equalverify
    44 4 trailer-field bytes-hex 00000000 bsv-push op-equalverify
    48 4 trailer-field bytes-hex 41000000 bsv-push op-equalverify
;

: authenticate ( script -- script )
    op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;

: allocate ( script -- script )
    ( Witness: current BIP143 ALL preimage. Reserve pays the fee. )
    op-depth op-1 op-numequalverify op-toaltstack check-context
    0 8 trailer-field root-amount bsv-push op-equalverify
    68 36 preimage-field op-hash256 4 32 preimage-field op-equalverify
    12 32 trailer-field free-outputs bsv-push op-equalverify
    authenticate
;

: unsigned-satoshis ( script -- script )
    bytes-hex 00 bsv-push op-cat op-bin2num
    op-dup 2100000000000000 bsv-num op-lessthanorequal op-verify
;

: serialized-pair-lock ( script -- script )
    ( Runtime: 93-byte state, covenant code -- length-prefixed lock. )
    op-swap bytes-hex 4c5d bsv-push op-swap op-cat bytes-hex ab bsv-push op-cat
    op-swap op-cat op-size pels-script-size op-swap op-cat
;

: check-opening-context ( script -- script )
    ( Runtime: funding next code -- same items. Alt: preimage. )
    check-context
    0 8 trailer-field credential-amount bsv-push op-equalverify
    op-2 op-pick op-size 36 bsv-num op-numequalverify
    68 36 preimage-field op-2dup op-equal op-not op-verify op-swap op-cat op-hash256
    4 32 preimage-field op-equalverify
    op-dup op-sha256 pair-code-hash bsv-push op-equalverify
    op-over op-size 60 bsv-num op-numequalverify op-drop
    op-over 52 8 take-field unsigned-satoshis minimum-price bsv-push unsigned-satoshis
    op-greaterthanorequal op-verify
;

: check-opening-outputs ( script -- script )
    round-domain bsv-push 68 36 preimage-field op-cat op-sha256
    op-2 op-pick op-cat op-dup
    bytes-hex 00 bsv-push op-swap op-cat op-2 op-pick serialized-pair-lock
    credential-amount bsv-push op-swap op-cat
    op-swap bytes-hex 01 bsv-push op-swap op-cat op-2 op-pick serialized-pair-lock
    op-3 op-pick 52 8 take-field op-swap op-cat op-cat op-hash256
    12 32 trailer-field op-equalverify
;

: open-auction ( script -- script )
    ( Witness: funding outpoint, bidder HASH160/Zone/price, paired code, ALL preimage. )
    op-depth op-4 op-numequalverify op-toaltstack
    check-opening-context check-opening-outputs
    op-2drop op-drop authenticate
;
