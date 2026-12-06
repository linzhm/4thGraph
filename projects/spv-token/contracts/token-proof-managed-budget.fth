REQUIRE token-proof-managed-funding.fth

bytes-param: verifier-satoshis 8 ;

: token-assert-budgeted-companion-parent ( script -- script )
    token-signed-companion-input
    5 bsv-num op-split op-swap bytes-hex ffffffff01 bsv-push op-equalverify
    op-8 op-split op-swap verifier-satoshis bsv-push op-equalverify
    token-signed-companion-output
;

: continuing-proof-managed-budgeted-token ( -- script )
    bsv-empty token-proof-state-context token-companion-context token-assert-budgeted-companion-parent
    token-read-two-input-context token-managed-action
;
