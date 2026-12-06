REQUIRE token-successors.fth

bytes-param: verifier-script-field-sha256 32 ;

: token-assert-companion-parent ( script -- script )
    ( Runtime: verifier outpoint serialized parent -- nothing. )
    ( This test parent has one empty input Script, one 1,000-satoshi output and zero locktime. )
    op-dup op-hash256 bytes-hex 00000000 bsv-push op-cat op-2 op-pick op-equalverify op-nip
    5 bsv-num op-split op-swap bytes-hex 0200000001 bsv-push op-equalverify
    36 bsv-num op-split op-nip
    14 bsv-num op-split op-swap bytes-hex 00ffffffff01e803000000000000 bsv-push op-equalverify
    op-size op-4 op-sub op-split bytes-hex 00000000 bsv-push op-equalverify
    op-sha256 verifier-script-field-sha256 bsv-push op-equalverify
;

: token-companion-context ( script -- script )
    ( Runtime: parent prevouts current-state authenticated-preimage -- current-state preimage outpoint parent. )
    op-2 op-roll
    op-over op-4 op-split op-nip 32 bsv-num op-split op-drop
    op-over op-size 72 bsv-num op-numequalverify op-hash256 op-equalverify
    op-dup 36 bsv-num op-split op-drop
    op-2 op-pick 68 bsv-num op-split op-nip 36 bsv-num op-split op-drop op-equalverify
    36 bsv-num op-split op-nip op-3 op-roll
;

: token-assert-companion ( script -- script )
    token-companion-context token-assert-companion-parent
;

: token-read-two-input-context ( script -- script )
    ( Runtime: current-state authenticated-preimage -- current-state previous-satoshis. )
    op-size 52 bsv-num op-sub op-split
    pels-assert-all pels-save-output-hash
    op-8 op-split op-drop op-swap
    pels-read-script-code op-toaltstack op-bin2num
;

: token-proof-state-context ( script -- script )
    op-depth 7 bsv-num op-numequalverify
    op-5 op-roll policy-digest bsv-push op-equalverify
    op-swap op-dup op-hash256 pels-bind-digest op-drop
    op-over token-owner op-toaltstack
;

: token-proof-context ( script -- script )
    ( Runtime: signature policy action parent prevouts preimage current -- signature action current previous-satoshis. )
    token-proof-state-context
    token-assert-companion token-read-two-input-context
;

: token-proof-assert-transfer ( script -- script )
    ( Runtime: signature recipient current previous-satoshis -- signature. )
    op-over token-units op-3 op-pick token-units op-sub
    op-dup op-0 op-greaterthanorequal op-verify
    op-fromaltstack token-ordered-outputs op-hash256 op-fromaltstack op-equalverify
    op-2drop op-2drop op-drop
;

: token-proof-holder-check ( script -- script )
    ( Runtime: signature | alt: current owner. )
    op-dup op-size op-1sub op-split op-nip bytes-hex 41 bsv-push op-equalverify
    op-fromaltstack op-checksig
;

: continuing-proof-token ( -- script )
    bsv-empty token-proof-context token-proof-assert-transfer token-proof-holder-check
;
