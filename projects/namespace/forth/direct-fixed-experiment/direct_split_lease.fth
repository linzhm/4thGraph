REQUIRE direct_prepaid_auction.fth

( Role 03 adds the hash of the canonical serialized Free output to the prepaid state. )

: split-serialize-lease ( script -- script )
    ( Runtime: 129-byte Lease state Lease suffix -- serialized Lease output. )
    op-swap bytes-hex 4c81 bsv-push op-swap op-cat
    bytes-hex ab bsv-push op-cat op-swap op-cat
    op-size pels-script-size op-swap op-cat
    credential-amount bsv-push op-swap op-cat
;

: split-next-lease ( script -- script )
    0 33 state-field op-2 op-pick 1 56 take-field op-cat
    bytes-hex 0000000000000000 bsv-push op-cat
    op-over 97 32 take-field op-cat
    script-code split-serialize-lease
;

: split-reclaim ( script -- script )
    confirmation-lease-inputs
    85 4 state-field exit-uint prepaid-expiry
    direct-prepaid-grace bsv-push exit-uint op-add op-1 op-sub
    44 4 trailer-field exit-uint op-numequalverify
    8 4 trailer-field bytes-hex feffffff bsv-push op-equalverify
    97 32 state-field 12 32 trailer-field op-equalverify
;

: split-owner-output ( script -- script )
    lifecycle-owner prepaid-owner-operation
    split-next-lease
    op-2 op-pick 0 1 take-field bytes-hex 02 bsv-push op-equal
    op-if
        bytes-hex d007000000000000 bsv-push payout-hash bsv-push settlement-p2pkh-output op-cat
    op-endif
    op-hash256 12 32 trailer-field op-equalverify
;

: split-sale-output ( script -- script )
    op-over 85 28 take-field
    bytes-hex 00000000000000000000000000000000000000000000000000000000 bsv-push op-equalverify
    paid-transfer-key
    lifecycle-same-owner op-not op-verify lifecycle-same-zone op-verify
    lifecycle-same-expiry op-verify
    split-next-lease
    op-2 op-pick 57 8 take-field op-dup positive-satoshis op-drop
    op-3 op-pick 65 20 take-field settlement-p2pkh-output op-cat
    op-hash256 12 32 trailer-field op-equalverify
;

: split-shared-owner-output ( script -- script )
    0 1 lifecycle-intent-field bytes-hex 04 bsv-push op-equal
    op-if
        op-over 85 28 take-field
        bytes-hex 00000000000000000000000000000000000000000000000000000000 bsv-push op-equalverify
        paid-transfer-key
        lifecycle-same-owner op-not op-verify lifecycle-same-zone op-verify
        lifecycle-same-expiry op-verify
    op-else
        lifecycle-owner prepaid-owner-operation
    op-endif
    split-next-lease
    op-2 op-pick 0 1 take-field bytes-hex 04 bsv-push op-equal
    op-if
        op-2 op-pick 57 8 take-field op-dup positive-satoshis op-drop
        op-3 op-pick 65 20 take-field settlement-p2pkh-output op-cat
    op-else
        op-2 op-pick 0 1 take-field bytes-hex 02 bsv-push op-equal
        op-if
            bytes-hex d007000000000000 bsv-push payout-hash bsv-push settlement-p2pkh-output op-cat
        op-endif
    op-endif
    op-hash256 12 32 trailer-field op-equalverify
;

: split-lease-context ( script -- script )
    op-swap op-toaltstack
    op-depth op-3 op-numequalverify
    op-size 129 bsv-num op-numequalverify
    0 1 state-field bytes-hex 03 bsv-push op-equalverify
    op-2 op-pick op-size 36 bsv-num op-numequalverify op-drop
    0 4 preimage-field bytes-hex 02000000 bsv-push op-equalverify
    48 4 trailer-field bytes-hex 41000000 bsv-push op-equalverify
    89 8 state-field bytes-hex 0000000000000000 bsv-push op-equalverify
    lifecycle-empty-payload
;

: split-lease-owner-context ( script -- script )
    confirmation-owner-funding
    85 4 state-field exit-uint prepaid-expiry op-drop
;

: split-bind-lease ( script -- script )
    op-2drop op-drop op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;

: direct-split-lease ( script -- script )
    split-lease-context
    op-if split-reclaim op-else
        split-lease-owner-context
        0 1 lifecycle-intent-field bytes-hex 04 bsv-push op-equal
        op-if split-sale-output op-else split-owner-output op-endif
    op-endif
    split-bind-lease
;

: direct-split-lease-shared-owner ( script -- script )
    split-lease-context
    op-if split-reclaim op-else
        split-lease-owner-context split-shared-owner-output
    op-endif
    split-bind-lease
;
