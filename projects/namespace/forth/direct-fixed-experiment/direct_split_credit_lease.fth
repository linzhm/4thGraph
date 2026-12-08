REQUIRE direct_split_lease.fth

( Term credits use the confirmation of the original delivery as their epoch. )
: split-credit-advance ( script -- script )
    confirmation-operation split-next-lease
    op-2 op-pick 0 1 take-field bytes-hex 02 bsv-push op-equal
    op-if
        bytes-hex d007000000000000 bsv-push payout-hash bsv-push settlement-p2pkh-output op-cat
    op-endif
    op-hash256 12 32 trailer-field op-equalverify
;

: split-credit-release ( script -- script )
    lifecycle-same-owner op-verify lifecycle-same-zone op-verify confirmation-same-credits op-verify
    97 32 state-field 12 32 trailer-field op-equalverify
;

: direct-split-credit-lease ( script -- script )
    split-lease-context op-not op-verify confirmation-owner-funding
    85 4 state-field confirmation-credits op-drop
    0 1 lifecycle-intent-field bytes-hex 04 bsv-push op-equal
    op-if split-sale-output op-else
        lifecycle-owner
        0 1 lifecycle-intent-field bytes-hex 03 bsv-push op-equal
        op-if split-credit-release op-else split-credit-advance op-endif
    op-endif
    split-bind-lease
;
