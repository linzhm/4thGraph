REQUIRE market-seven.fth

( Only role 03 may use owner intent 01. All other paths retain v7 semantics. )
: lease-transfer-v8 ( script -- script )
    op-dup 0 1 take-field bytes-hex 03 bsv-push op-equal
    op-if op-2 op-pick 0 1 take-field bytes-hex 01 bsv-push op-equal
    op-else op-0 op-endif
    op-if
        split-lease-context op-not op-verify confirmation-owner-funding
        lifecycle-owner
        lifecycle-same-owner op-not op-verify lifecycle-same-zone op-verify
        85 4 state-field confirmation-credits direct-renewal-credits bsv-num op-add
        op-2 op-pick 53 4 take-field confirmation-credits op-numequalverify
        split-next-lease
        0 buyout-occupancy 1 buyout-occupancy 2 buyout-occupancy 3 buyout-occupancy 4 buyout-occupancy
        mixed-end split-bind-lease
    op-else lease-market-v7 op-endif
;
