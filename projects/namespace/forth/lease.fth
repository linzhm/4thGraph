REQUIRE stdlib/wallet/pels-binding.fth
REQUIRE stdlib/wallet/pels-successor.fth

( State: round32, owner hash20, record root32, expiry LE4. )
( Witness: funding outpoint, mode+next fields, change or empty, owner sig/pubkey, ALL preimage. )

bytes-param: lease-amount 8 ;
bytes-param: renewal-price 8 ;
bytes-param: renewal-period 4 ;
bytes-param: renewal-recipient 20 ;

: take-field ( script cell cell -- script )
    rot rot bsv-num op-split op-nip swap bsv-num op-split op-drop
;

: state-field ( script cell cell -- script )
    rot op-dup rot rot take-field
;

: intent-field ( script cell cell -- script )
    rot op-2 op-pick rot rot take-field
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

: unsigned-number ( script -- script )
    bytes-hex 00 bsv-push op-cat op-bin2num
;

: expiry-number ( script -- script )
    unsigned-number
    op-dup op-0 op-greaterthan op-verify
    op-dup 500000000 bsv-num op-lessthan op-verify
;

: check-owner ( script -- script )
    ( Stack: funding intent change signature pubkey state. Alt: preimage. )
    op-size 88 bsv-num op-numequalverify
    op-over op-size 33 bsv-num op-numequalverify op-drop
    32 20 state-field op-2 op-pick op-hash160 op-equalverify
    op-toaltstack
    op-over op-size op-1 op-sub op-split op-nip bytes-hex 41 bsv-push op-equalverify
    op-checksigverify op-fromaltstack
;

: check-context ( script -- script )
    ( Stack: funding intent change state. Alt: preimage. )
    op-3 op-pick op-size 36 bsv-num op-numequalverify op-drop
    op-2 op-pick op-size 57 bsv-num op-numequalverify op-drop
    0 4 preimage-field bytes-hex 02000000 bsv-push op-equalverify
    44 4 trailer-field bytes-hex 00000000 bsv-push op-equalverify
    48 4 trailer-field bytes-hex 41000000 bsv-push op-equalverify
    100 4 preimage-field bytes-hex 00000000 bsv-push op-equalverify
    0 8 trailer-field lease-amount bsv-push op-equalverify
    68 36 preimage-field op-4 op-pick op-2dup op-equal op-not op-verify
    op-cat op-hash256 4 32 preimage-field op-equalverify
;

: same-owner ( script -- script )
    32 20 state-field op-3 op-pick 1 20 take-field op-equal
;

: same-zone ( script -- script )
    52 32 state-field op-3 op-pick 21 32 take-field op-equal
;

: same-expiry ( script -- script )
    84 4 state-field op-3 op-pick 53 4 take-field op-equal
;

: check-operation ( script -- script )
    84 4 state-field expiry-number op-drop
    53 4 intent-field expiry-number op-drop
    0 1 intent-field bytes-hex 00 bsv-push op-equal
    op-if
        same-owner op-verify same-zone op-not op-verify same-expiry op-verify
    op-else
        0 1 intent-field bytes-hex 01 bsv-push op-equal
        op-if
            same-owner op-not op-verify same-zone op-verify same-expiry op-verify
        op-else
            0 1 intent-field bytes-hex 02 bsv-push op-equalverify
            same-owner op-verify same-zone op-verify
            84 4 state-field unsigned-number renewal-period bsv-push unsigned-number op-add
            op-3 op-pick 53 4 take-field unsigned-number op-numequalverify
        op-endif
    op-endif
;

: p2pkh-output ( script -- script )
    ( Stack top: amount LE8, HASH160. )
    bytes-hex 1976a914 bsv-push op-swap op-cat bytes-hex 88ac bsv-push op-cat op-cat
;

: successor ( script -- script )
    0 32 state-field op-3 op-pick 1 56 take-field op-cat
    bytes-hex 4c58 bsv-push op-swap op-cat bytes-hex ab bsv-push op-cat
    script-code op-cat op-size pels-script-size op-swap op-cat
    lease-amount bsv-push op-swap op-cat
;

: append-renewal ( script -- script )
    op-3 op-pick 0 1 take-field bytes-hex 02 bsv-push op-equal
    op-if renewal-price bsv-push renewal-recipient bsv-push p2pkh-output op-cat op-endif
;

: append-change ( script -- script )
    op-2 op-pick op-size op-0 op-numequal
    op-if
        op-drop
    op-else
        op-size 28 bsv-num op-numequalverify op-8 op-split
        op-over unsigned-number op-dup op-0 op-greaterthan op-verify
        2100000000000000 bsv-num op-lessthanorequal op-verify
        p2pkh-output op-cat
    op-endif
;

: lease ( script -- script )
    op-depth op-7 op-numequalverify op-swap op-toaltstack
    check-owner check-context check-operation
    successor append-renewal append-change op-hash256 12 32 trailer-field op-equalverify
    op-2drop op-2drop op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;
