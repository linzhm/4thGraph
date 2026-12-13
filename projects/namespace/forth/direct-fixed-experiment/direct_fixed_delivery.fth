REQUIRE direct_split_credit_lease.fth

bytes-param: fixed-delivery-sequence 4 ;

( The 4-byte schedule value is the earliest public delivery height. )
: fixed-delivery-settle ( script -- script )
    op-depth op-3 op-numequalverify
    bytes-hex 0000000000000000 bsv-push incremental-check-held
    93 4 state-field exit-height-number op-1 op-sub
    44 4 trailer-field exit-uint op-numequalverify
    8 4 trailer-field fixed-delivery-sequence bsv-push op-equalverify
    1 84 state-field bytes-hex 03 bsv-push op-swap op-cat
    direct-prepaid-term bsv-push op-cat
    bytes-hex 0000000000000000 bsv-push op-cat
    exit-free-state bsv-push lifecycle-reserve-output op-hash256 op-cat
    direct-split-lease-code bsv-push split-serialize-lease
    op-hash256 12 32 trailer-field op-equalverify
;

: direct-fixed-delivery ( script -- script )
    op-swap op-toaltstack weighted-context
    0 1 state-field bytes-hex 02 bsv-push op-equal
    op-if
        direct-open-root weighted-open-inputs
        op-over 60 4 take-field exit-height-number op-drop
        weighted-open-outputs
    op-else
        incremental-pair-role
        93 4 state-field exit-height-number op-drop
        incremental-pair-prevouts lifecycle-empty-payload
        op-if fixed-delivery-settle op-else direct-bid op-endif
    op-endif
    op-2drop op-drop op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;
