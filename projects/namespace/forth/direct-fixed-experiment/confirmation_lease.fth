REQUIRE lifecycle.fth

( Same funding, payload, state stack and ALL preimage as lifecycle. )
( Role 03 stores round, controller, Zone, credited blocks LE4 and eight zero bytes. )
( Chain confirmation supplies the lease epoch outside this lock. No public reclaim branch. )

: confirmation-credits ( script -- script )
    exit-uint op-dup 100000000 bsv-num op-lessthanorequal op-verify
;

: confirmation-settle ( script -- script )
    93 4 state-field lifecycle-height 5 bsv-num op-sub
    44 4 trailer-field exit-uint op-numequalverify
    8 4 trailer-field bytes-hex feffffff bsv-push op-equalverify

    1 84 state-field bytes-hex 03 bsv-push op-swap op-cat
    bytes-hex 140000000000000000000000 bsv-push op-cat lifecycle-reserve-output
    op-over 85 8 take-field payout-hash bsv-push settlement-p2pkh-output op-cat
    op-hash256 12 32 trailer-field op-equalverify
;

: confirmation-lease-inputs ( script -- script )
    100 4 preimage-field bytes-hex 00000000 bsv-push op-equalverify
    0 8 trailer-field credential-amount bsv-push op-equalverify
    68 36 preimage-field op-3 op-pick op-2dup op-equal op-not op-verify
    op-cat op-hash256 4 32 preimage-field op-equalverify
;

: confirmation-owner-funding ( script -- script )
    confirmation-lease-inputs
    44 4 trailer-field bytes-hex 00000000 bsv-push op-equalverify
    8 4 trailer-field bytes-hex ffffffff bsv-push op-equalverify
;

: confirmation-owner-context ( script -- script )
    confirmation-owner-funding
    85 4 state-field confirmation-credits op-drop
    89 8 state-field bytes-hex 0000000000000000 bsv-push op-equalverify
    lifecycle-owner
;

: confirmation-same-credits ( script -- script )
    85 4 state-field op-2 op-pick 53 4 take-field op-equal
;

: confirmation-operation ( script -- script )
    0 1 lifecycle-intent-field bytes-hex 00 bsv-push op-equal
    op-if
        lifecycle-same-owner op-verify lifecycle-same-zone op-not op-verify
        confirmation-same-credits op-verify
    op-else
        0 1 lifecycle-intent-field bytes-hex 01 bsv-push op-equal
        op-if
            lifecycle-same-owner op-not op-verify lifecycle-same-zone op-verify
            confirmation-same-credits op-verify
        op-else
            0 1 lifecycle-intent-field bytes-hex 02 bsv-push op-equalverify
            lifecycle-same-owner op-verify lifecycle-same-zone op-verify
            85 4 state-field exit-uint direct-renewal-credits bsv-num op-add
            op-2 op-pick 53 4 take-field confirmation-credits op-numequalverify
        op-endif
    op-endif
;

: confirmation-advance ( script -- script )
    confirmation-operation
    0 33 state-field op-2 op-pick 1 56 take-field op-cat
    bytes-hex 0000000000000000 bsv-push op-cat lifecycle-reserve-output
    op-2 op-pick 0 1 take-field bytes-hex 02 bsv-push op-equal
    op-if
        bytes-hex d007000000000000 bsv-push payout-hash bsv-push settlement-p2pkh-output op-cat
    op-endif
    op-hash256 12 32 trailer-field op-equalverify
;

: confirmation-release ( script -- script )
    lifecycle-same-owner op-verify lifecycle-same-zone op-verify confirmation-same-credits op-verify
    exit-free-state bsv-push lifecycle-reserve-output
    op-hash256 12 32 trailer-field op-equalverify
;

: confirmation-auction ( script -- script )
    exit-check-pair lifecycle-empty-payload
    op-if exit-cancel op-else
        op-over bytes-hex 01 bsv-push op-equal
        op-if confirmation-settle op-else exit-bid op-endif
    op-endif
;

: confirmation-lease ( script -- script )
    op-depth op-4 op-numequalverify op-swap op-toaltstack exit-context
    0 1 state-field bytes-hex 02 bsv-push op-equal
    op-if lifecycle-open op-else
        0 1 state-field bytes-hex 03 bsv-push op-equal
        op-if
            confirmation-owner-context
            0 1 lifecycle-intent-field bytes-hex 03 bsv-push op-equal
            op-if confirmation-release op-else confirmation-advance op-endif
        op-else
            confirmation-auction
        op-endif
    op-endif
    op-2drop op-drop op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;
