REQUIRE direct_auction.fth

( This profile commits an absolute expiry in role 03 bytes 85..89. )
bytes-param: direct-prepaid-term 4 ;
bytes-param: direct-prepaid-grace 4 ;

: prepaid-expiry ( script -- script )
    ( Runtime: expiry -- expiry, with the entire grace still in height-lock mode. )
    op-dup op-0 op-greaterthan op-verify
    op-dup direct-prepaid-grace bsv-push exit-uint op-add
    500000000 bsv-num op-lessthan op-verify
;

: prepaid-initial-lease ( script -- script )
    incremental-settle-context
    op-over 37 8 take-field bytes-hex 0000000000000000 bsv-push op-equalverify
    1 84 state-field bytes-hex 03 bsv-push op-swap op-cat
    op-2 op-pick 1 4 take-field exit-uint
    1008 bsv-num op-add direct-prepaid-term bsv-push exit-uint op-add
    prepaid-expiry op-4 op-num2bin op-cat
    bytes-hex 0000000000000000 bsv-push op-cat lifecycle-reserve-output
    incremental-observation-output
    op-hash256 12 32 trailer-field op-equalverify
;

: prepaid-reclaim ( script -- script )
    confirmation-lease-inputs
    85 4 state-field exit-uint prepaid-expiry
    direct-prepaid-grace bsv-push exit-uint op-add op-1 op-sub
    44 4 trailer-field exit-uint op-numequalverify
    8 4 trailer-field bytes-hex feffffff bsv-push op-equalverify
    exit-free-state bsv-push lifecycle-reserve-output
    op-hash256 12 32 trailer-field op-equalverify
;

: prepaid-owner-operation ( script -- script )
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
            85 4 state-field exit-uint direct-prepaid-term bsv-push exit-uint op-add
            prepaid-expiry op-2 op-pick 53 4 take-field exit-uint op-numequalverify
        op-endif
    op-endif
;

: prepaid-owner-output ( script -- script )
    lifecycle-owner prepaid-owner-operation
    0 33 state-field op-2 op-pick 1 56 take-field op-cat
    bytes-hex 0000000000000000 bsv-push op-cat lifecycle-reserve-output
    op-2 op-pick 0 1 take-field bytes-hex 02 bsv-push op-equal
    op-if
        bytes-hex d007000000000000 bsv-push payout-hash bsv-push settlement-p2pkh-output op-cat
    op-endif
    op-hash256 12 32 trailer-field op-equalverify
;

: prepaid-lease ( script -- script )
    op-depth op-3 op-numequalverify
    89 8 state-field bytes-hex 0000000000000000 bsv-push op-equalverify
    lifecycle-empty-payload
    op-if prepaid-reclaim op-else
        confirmation-owner-funding
        85 4 state-field exit-uint prepaid-expiry op-drop
        0 1 lifecycle-intent-field bytes-hex 04 bsv-push op-equal
        op-if
            op-over 85 8 take-field bytes-hex 0000000000000000 bsv-push op-equalverify
            paid-transfer-key paid-transfer-sale
        op-else prepaid-owner-output op-endif
    op-endif
;

: direct-prepaid-auction ( script -- script )
    op-swap op-toaltstack weighted-context
    0 1 state-field bytes-hex 02 bsv-push op-equal
    op-if direct-open-root weighted-open op-else
        0 1 state-field bytes-hex 03 bsv-push op-equal
        op-if prepaid-lease op-else
            incremental-pair-inputs
            op-over op-size 45 bsv-num op-numequal op-nip
            op-if prepaid-initial-lease op-else direct-bid op-endif
        op-endif
    op-endif
    op-2drop op-drop op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;
