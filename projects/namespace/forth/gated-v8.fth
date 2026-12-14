REQUIRE direct-fixed-experiment/direct_fixed_delivery.fth

: gated-v8 ( script -- script )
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
        op-if settle-gate bsv-cat-code fixed-delivery-settle op-else direct-bid op-endif
    op-endif
    op-2drop op-drop op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;
