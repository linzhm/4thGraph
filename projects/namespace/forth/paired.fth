REQUIRE stdlib/wallet/pels-binding.fth
REQUIRE stdlib/wallet/pels-successor.fth

( Both covenant roles share code; their locking prefixes carry distinct roles. )
( Witness: appended funding outpoint or empty, next leader/zone/price or empty, ALL preimage. )

bytes-param: close-height 4 ;
bytes-param: expiry-height 4 ;
bytes-param: lease-amount 8 ;
bytes-param: payout-hash 20 ;
bytes-param: credential-amount 8 ;

: take-field ( script cell cell -- script )
    rot rot bsv-num op-split op-nip swap bsv-num op-split op-drop
;

: state-field ( script cell cell -- script )
    rot op-dup rot rot take-field
;

: saved-preimage ( script -- script )
    op-fromaltstack op-dup op-toaltstack
;

: preimage-field ( script cell cell -- script )
    rot saved-preimage rot rot take-field
;

: split-trailer ( script -- script )
    saved-preimage op-size 52 bsv-num op-sub op-split
;

: trailer-field ( script cell cell -- script )
    rot split-trailer op-nip rot rot take-field
;

: script-code ( script -- script )
    split-trailer op-drop pels-read-script-code
;

REQUIRE settlement.fth

: check-pair ( script -- script )
    ( Stack: funding next state. Alt: preimage. )
    op-size 93 bsv-num op-numequalverify
    0 1 state-field op-dup bytes-hex 00 bsv-push op-equal
    op-swap bytes-hex 01 bsv-push op-equal op-boolor op-verify
    0 4 preimage-field bytes-hex 02000000 bsv-push op-equalverify
    48 4 trailer-field bytes-hex 41000000 bsv-push op-equalverify
    0 1 state-field bytes-hex 000000 bsv-push op-cat
    100 4 preimage-field op-equalverify

    0 1 state-field bytes-hex 00 bsv-push op-equal
    op-if credential-amount bsv-push op-else 85 8 state-field op-endif
    0 8 trailer-field op-equalverify

    op-2 op-pick op-size op-nip op-dup op-0 op-numequal
    op-swap 36 bsv-num op-numequal op-boolor op-verify
    68 32 preimage-field op-dup bytes-hex 00000000 bsv-push op-cat
    op-swap bytes-hex 01000000 bsv-push op-cat op-cat
    op-3 op-pick op-cat op-hash256 4 32 preimage-field op-equalverify
;

: positive-satoshis ( script -- script )
    bytes-hex 00 bsv-push op-cat op-bin2num
    op-dup op-0 op-greaterthan op-verify
    op-dup 2100000000000000 bsv-num op-lessthanorequal op-verify
;

: serialized-lock ( script -- script )
    ( Stack top: next 93-byte locking state. )
    bytes-hex 4c5d bsv-push op-swap op-cat bytes-hex ab bsv-push op-cat
    script-code op-cat op-size pels-script-size op-swap op-cat
;

: bid-outputs ( script -- script )
    ( Recreate both roles from the same next state and refund the prior escrow. )
    1 32 state-field op-2 op-pick op-cat op-dup
    bytes-hex 00 bsv-push op-swap op-cat serialized-lock
    credential-amount bsv-push op-swap op-cat
    op-swap bytes-hex 01 bsv-push op-swap op-cat serialized-lock
    op-3 op-pick 52 8 take-field op-swap op-cat op-cat
    op-over 85 8 take-field op-2 op-pick 33 20 take-field
    settlement-p2pkh-output op-cat op-hash256
    12 32 trailer-field op-equalverify
;

: bid-pair ( script -- script )
    op-over op-size 60 bsv-num op-numequalverify op-drop
    44 4 trailer-field bytes-hex 00000000 bsv-push op-equalverify
    op-over 52 8 take-field positive-satoshis 10 bsv-num op-mul
    op-over 85 8 take-field positive-satoshis 11 bsv-num op-mul
    op-greaterthanorequal op-verify
    bid-outputs
;

: paired ( script -- script )
    op-depth op-4 op-numequalverify op-swap op-toaltstack
    check-pair
    op-2 op-pick op-size op-nip op-0 op-numequal
    op-if settle-pair op-else bid-pair op-endif
    op-2drop op-drop op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;
