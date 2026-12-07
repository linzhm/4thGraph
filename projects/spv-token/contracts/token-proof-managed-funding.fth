REQUIRE token-proof-management.fth

: token-signed-companion-input ( script -- script )
    ( Runtime: verifier outpoint serialized parent -- parent sequence and outputs. )
    op-dup op-hash256 bytes-hex 00000000 bsv-push op-cat op-2 op-pick op-equalverify op-nip
    5 bsv-num op-split op-swap bytes-hex 0200000001 bsv-push op-equalverify
    36 bsv-num op-split op-nip
    ( A standard compressed-key P2PKH input has a nonempty, one-byte CompactSize Script length. )
    op-1 op-split op-swap op-bin2num
    op-dup op-1 128 bsv-num op-within op-verify
    op-split op-nip
;

: token-signed-companion-output ( script -- script )
    op-size op-4 op-sub op-split bytes-hex 00000000 bsv-push op-equalverify
    op-sha256 verifier-script-field-sha256 bsv-push op-equalverify
;

: token-assert-signed-companion-parent ( script -- script )
    token-signed-companion-input
    13 bsv-num op-split op-swap bytes-hex ffffffff01e803000000000000 bsv-push op-equalverify
    token-signed-companion-output
;

: continuing-proof-managed-funded-token ( -- script )
    bsv-empty token-proof-state-context token-companion-context token-assert-signed-companion-parent
    token-read-two-input-context token-managed-action
;
