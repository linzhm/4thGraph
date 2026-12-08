REQUIRE confirmation_lease.fth

( Fixed opening slot for this reference profile, encoded in the legacy height field. )
bytes-param: paid-transfer-height-slot 4 ;

( Mode 04 payload: next owner, Zone, credits, price, seller HASH160, )
( change, change HASH160, seller compressed key and ALL|FORKID signature. )

: paid-transfer-key ( script -- script )
    op-over op-size 146 bsv-num op-greaterthan op-verify op-drop
    op-over 146 bsv-num op-split op-nip
    op-dup op-size op-1 op-sub op-split op-nip bytes-hex 41 bsv-push op-equalverify
    op-2 op-pick 113 33 take-field
    op-dup 0 1 take-field op-dup bytes-hex 02 bsv-push op-equal
    op-swap bytes-hex 03 bsv-push op-equal op-boolor op-verify
    op-dup op-hash160 op-3 op-pick 33 20 take-field op-equalverify
    op-checksigverify
;

: paid-transfer-owner ( script -- script )
    confirmation-owner-funding
    85 4 state-field confirmation-credits op-drop
    89 8 state-field bytes-hex 0000000000000000 bsv-push op-equalverify
    paid-transfer-key
;

: paid-transfer-sale ( script -- script )
    lifecycle-same-owner op-not op-verify lifecycle-same-zone op-verify
    confirmation-same-credits op-verify
    0 33 state-field op-2 op-pick 1 56 take-field op-cat
    bytes-hex 0000000000000000 bsv-push op-cat lifecycle-reserve-output

    op-2 op-pick 57 8 take-field op-dup positive-satoshis op-drop
    op-3 op-pick 65 20 take-field settlement-p2pkh-output op-cat

    op-2 op-pick 85 8 take-field op-dup exit-uint op-0 op-numequal
    op-if
        op-drop op-2 op-pick 93 20 take-field
        bytes-hex 0000000000000000000000000000000000000000 bsv-push op-equalverify
    op-else
        op-dup positive-satoshis op-drop
        op-3 op-pick 93 20 take-field settlement-p2pkh-output op-cat
    op-endif
    op-hash256 12 32 trailer-field op-equalverify
;

: paid-transfer-lease ( script -- script )
    op-depth op-4 op-numequalverify op-swap op-toaltstack exit-context
    0 1 state-field bytes-hex 02 bsv-push op-equal
    op-if
        op-over 60 4 take-field paid-transfer-height-slot bsv-push op-equalverify
        lifecycle-open
    op-else
        0 1 state-field bytes-hex 03 bsv-push op-equal
        op-if
            0 1 lifecycle-intent-field bytes-hex 04 bsv-push op-equal
            op-if
                paid-transfer-owner paid-transfer-sale
            op-else
                confirmation-owner-context
                0 1 lifecycle-intent-field bytes-hex 03 bsv-push op-equal
                op-if confirmation-release op-else confirmation-advance op-endif
            op-endif
        op-else
            exit-check-pair
            op-over bytes-hex 01 bsv-push op-equal
            op-if confirmation-settle op-else exit-bid op-endif
        op-endif
    op-endif
    op-2drop op-drop op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;
