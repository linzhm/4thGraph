REQUIRE ../paired.fth

( Free, C and A use the same suffix. Runtime witness is funding, payload, ALL preimage. )
( State is role || round || bidder hash || Zone || price LE8 || first exit height LE4. )
bytes-param: exit-free-state 97 ;
bytes-param: exit-domain 32 ;
bytes-param: exit-price-floor 8 ;

: exit-uint ( script -- script )
    bytes-hex 00 bsv-push op-cat op-bin2num
;

: exit-height-number ( script -- script )
    exit-uint
    op-dup op-1 op-greaterthan op-verify
    op-dup 500000000 bsv-num op-lessthan op-verify
;

: exit-lock ( script -- script )
    bytes-hex 4c61 bsv-push op-swap op-cat bytes-hex ab bsv-push op-cat
    script-code op-cat op-size pels-script-size op-swap op-cat
;

: exit-pair-outputs ( script -- script )
    ( Runtime: paired fields -- serialized C and A outputs. )
    op-dup bytes-hex 00 bsv-push op-swap op-cat exit-lock
    credential-amount bsv-push op-swap op-cat
    op-over bytes-hex 01 bsv-push op-swap op-cat exit-lock
    op-2 op-pick 84 8 take-field op-swap op-cat op-cat op-nip
;

: exit-refund ( script -- script )
    ( Runtime: funding payload state serialized-outputs -- funding payload state. )
    op-over 85 8 take-field op-2 op-pick 33 20 take-field
    settlement-p2pkh-output op-cat op-hash256 12 32 trailer-field op-equalverify
;

: exit-context ( script -- script )
    op-size 97 bsv-num op-numequalverify
    op-2 op-pick op-size 36 bsv-num op-numequalverify op-drop
    0 4 preimage-field bytes-hex 02000000 bsv-push op-equalverify
    48 4 trailer-field bytes-hex 41000000 bsv-push op-equalverify
;

: exit-open ( script -- script )
    op-dup exit-free-state bsv-push op-equalverify
    100 4 preimage-field bytes-hex 00000000 bsv-push op-equalverify
    0 8 trailer-field credential-amount bsv-push op-equalverify
    68 36 preimage-field op-3 op-pick op-cat op-hash256 4 32 preimage-field op-equalverify
    44 4 trailer-field bytes-hex 00000000 bsv-push op-equalverify
    op-over op-size 64 bsv-num op-numequalverify op-drop
    op-over 52 8 take-field positive-satoshis exit-price-floor bsv-push positive-satoshis
    op-greaterthanorequal op-verify
    op-over 60 4 take-field exit-height-number op-drop
    exit-domain bsv-push 68 36 preimage-field op-cat
    op-2 op-pick 60 4 take-field op-cat op-sha256 op-2 op-pick op-cat
    exit-pair-outputs op-hash256 12 32 trailer-field op-equalverify
;

: exit-check-pair ( script -- script )
    0 1 state-field op-dup bytes-hex 00 bsv-push op-equal
    op-swap bytes-hex 01 bsv-push op-equal op-boolor op-verify
    0 1 state-field bytes-hex 000000 bsv-push op-cat
    100 4 preimage-field op-equalverify
    0 1 state-field bytes-hex 00 bsv-push op-equal
    op-if credential-amount bsv-push op-else 85 8 state-field op-endif
    0 8 trailer-field op-equalverify
    68 32 preimage-field op-dup bytes-hex 00000000 bsv-push op-cat
    op-swap bytes-hex 01000000 bsv-push op-cat op-cat
    op-3 op-pick op-cat op-hash256 4 32 preimage-field op-equalverify
;

: exit-bid ( script -- script )
    op-over op-size 60 bsv-num op-numequalverify op-drop
    44 4 trailer-field bytes-hex 00000000 bsv-push op-equalverify
    op-over 52 8 take-field positive-satoshis 10 bsv-num op-mul
    op-over 85 8 take-field positive-satoshis 11 bsv-num op-mul
    op-greaterthanorequal op-verify
    1 32 state-field op-2 op-pick op-cat op-over 93 4 take-field op-cat
    exit-pair-outputs exit-refund
;

: exit-cancel ( script -- script )
    93 4 state-field exit-height-number op-1 op-sub
    44 4 trailer-field exit-uint op-numequalverify
    8 4 trailer-field bytes-hex feffffff bsv-push op-equalverify
    exit-free-state bsv-push exit-lock credential-amount bsv-push op-swap op-cat
    exit-refund
;

: exit-pair ( script -- script )
    op-depth op-4 op-numequalverify op-swap op-toaltstack exit-context
    0 1 state-field bytes-hex 02 bsv-push op-equal
    op-if exit-open op-else
        exit-check-pair
        op-over op-size op-nip op-0 op-numequal
        op-if exit-cancel op-else exit-bid op-endif
    op-endif
    op-2drop op-drop op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;
