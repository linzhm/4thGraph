REQUIRE exit_pair.fth

( Common runtime stack is funding payload state. The authenticated ALL preimage is on altstack. )
( Free, C, A and Lease each carry a 97-byte state and share this exact code suffix. )

: lifecycle-height ( script -- script )
    exit-uint
    op-dup 5 bsv-num op-greaterthan op-verify
    op-dup 40 bsv-num op-add 500000000 bsv-num op-lessthan op-verify
;

: lifecycle-reserve-output ( script -- script )
    exit-lock credential-amount bsv-push op-swap op-cat
;

: lifecycle-open ( script -- script )
    op-over 60 4 take-field lifecycle-height op-drop
    exit-open
;

: lifecycle-settle ( script -- script )
    93 4 state-field lifecycle-height 5 bsv-num op-sub
    44 4 trailer-field exit-uint op-numequalverify
    8 4 trailer-field bytes-hex feffffff bsv-push op-equalverify

    1 84 state-field bytes-hex 03 bsv-push op-swap op-cat
    op-over 93 4 take-field exit-uint
    op-dup 20 bsv-num op-add op-4 op-num2bin
    op-swap 40 bsv-num op-add op-4 op-num2bin
    op-cat bytes-hex 04000000 bsv-push op-cat op-cat
    lifecycle-reserve-output
    op-over 85 8 take-field payout-hash bsv-push settlement-p2pkh-output
    op-cat op-hash256 12 32 trailer-field op-equalverify
;

: lifecycle-lease-context ( script -- script )
    100 4 preimage-field bytes-hex 00000000 bsv-push op-equalverify
    0 8 trailer-field credential-amount bsv-push op-equalverify
    68 36 preimage-field op-3 op-pick op-2dup op-equal op-not op-verify
    op-cat op-hash256 4 32 preimage-field op-equalverify

    85 4 state-field exit-height-number
    op-over 89 4 take-field exit-height-number op-lessthanorequal op-verify
    93 4 state-field exit-uint op-4 op-lessthanorequal op-verify
;

: lifecycle-reclaim ( script -- script )
    89 4 state-field exit-height-number op-1 op-sub
    44 4 trailer-field exit-uint op-numequalverify
    8 4 trailer-field bytes-hex feffffff bsv-push op-equalverify
    exit-free-state bsv-push lifecycle-reserve-output
    op-hash256 12 32 trailer-field op-equalverify
;

: lifecycle-intent-field ( script cell cell -- script )
    rot op-over rot rot take-field
;

: lifecycle-owner ( script -- script )
    ( Normal payload is mode, next controller, next Zone, next expiry, controller key and signature. )
    op-over op-size 90 bsv-num op-greaterthan op-verify op-drop
    op-over 90 bsv-num op-split op-nip
    op-dup op-size op-1 op-sub op-split op-nip bytes-hex 41 bsv-push op-equalverify
    op-2 op-pick 57 33 take-field
    op-dup op-hash160 op-3 op-pick 33 20 take-field op-equalverify
    op-checksigverify
;

: lifecycle-same-owner ( script -- script )
    33 20 state-field op-2 op-pick 1 20 take-field op-equal
;

: lifecycle-same-zone ( script -- script )
    53 32 state-field op-2 op-pick 21 32 take-field op-equal
;

: lifecycle-same-expiry ( script -- script )
    85 4 state-field op-2 op-pick 53 4 take-field op-equal
;

: lifecycle-operation ( script -- script )
    0 1 lifecycle-intent-field bytes-hex 00 bsv-push op-equal
    op-if
        lifecycle-same-owner op-verify lifecycle-same-zone op-not op-verify
        lifecycle-same-expiry op-verify
    op-else
        0 1 lifecycle-intent-field bytes-hex 01 bsv-push op-equal
        op-if
            lifecycle-same-owner op-not op-verify lifecycle-same-zone op-verify
            lifecycle-same-expiry op-verify
        op-else
            0 1 lifecycle-intent-field bytes-hex 02 bsv-push op-equalverify
            lifecycle-same-owner op-verify lifecycle-same-zone op-verify
            85 4 state-field exit-uint 10 bsv-num op-add
            op-2 op-pick 53 4 take-field exit-uint op-numequalverify
            89 4 state-field exit-height-number
            op-2 op-pick 53 4 take-field exit-uint op-greaterthanorequal op-verify
        op-endif
    op-endif
;

: lifecycle-advance ( script -- script )
    44 4 trailer-field bytes-hex 00000000 bsv-push op-equalverify
    8 4 trailer-field bytes-hex ffffffff bsv-push op-equalverify
    lifecycle-owner lifecycle-operation

    0 33 state-field op-2 op-pick 1 56 take-field op-cat
    op-over 89 4 take-field op-cat
    op-over 93 4 take-field exit-uint op-dup op-0 op-greaterthan op-verify
    op-1 op-sub op-4 op-num2bin op-cat lifecycle-reserve-output
    op-2 op-pick 0 1 take-field bytes-hex 02 bsv-push op-equal
    op-if
        bytes-hex d007000000000000 bsv-push payout-hash bsv-push settlement-p2pkh-output op-cat
    op-endif
    op-hash256 12 32 trailer-field op-equalverify
;

: lifecycle-empty-payload ( script -- script )
    op-over op-size op-nip op-0 op-numequal
;

: lifecycle ( script -- script )
    op-depth op-4 op-numequalverify op-swap op-toaltstack exit-context
    0 1 state-field bytes-hex 02 bsv-push op-equal
    op-if lifecycle-open op-else
        0 1 state-field bytes-hex 03 bsv-push op-equal
        op-if
            lifecycle-lease-context lifecycle-empty-payload
            op-if lifecycle-reclaim op-else lifecycle-advance op-endif
        op-else
            exit-check-pair lifecycle-empty-payload
            op-if exit-cancel op-else
                op-over bytes-hex 01 bsv-push op-equal
                op-if lifecycle-settle op-else exit-bid op-endif
            op-endif
        op-endif
    op-endif
    op-2drop op-drop op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;
