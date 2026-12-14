REQUIRE claim-ten.fth

( Tail is share A, share B, sponsor. Authenticate slot membership and complete ordering. )
: batch-share ( script -- script )
    terminal-id bsv-push op-drop
    op-depth op-3 op-numequalverify op-toaltstack
    48 4 trailer-field bytes-hex 41000000 bsv-push op-equalverify
    0 8 trailer-field 100 bsv-num op-8 op-num2bin op-equalverify
    op-over op-size 108 bsv-num op-numequalverify
    op-dup 0 36 take-field 68 36 preimage-field op-equal
    op-swap 36 36 take-field 68 36 preimage-field op-equal op-boolor op-verify
    op-dup op-hash256 bytes-hex 00000000 bsv-push op-cat
    op-rot op-cat op-hash256 4 32 preimage-field op-equalverify
    ( Bounded fixture parents: transfer or two-input covenant plus empty sponsor. )
    4 bsv-num op-split op-nip op-1 op-split op-swap
    op-dup bytes-hex 04 bsv-push op-equal
    op-if op-drop claim-skip claim-skip
    op-else
    op-dup bytes-hex 03 bsv-push op-equal
    op-if op-drop claim-skip
    op-else bytes-hex 02 bsv-push op-equalverify op-endif op-endif
    claim-skip
    36 bsv-num op-split op-nip op-1 op-split op-swap bytes-hex 00 bsv-push op-equalverify
    4 bsv-num op-split op-nip op-1 op-split op-swap
    exit-uint op-1 7 bsv-num op-within op-verify
    ( Verify exact first output framing and approved named Lease suffix. )
    named-output-size bsv-num op-split op-drop
    op-dup 143 bsv-num op-split op-nip op-sha256 named-code-hash bsv-push op-equalverify
    op-dup 0 14 take-field named-header bsv-push op-equalverify
    op-dup 142 1 take-field bytes-hex ab bsv-push op-equalverify
    op-dup 46 20 take-field 200 bsv-num op-8 op-num2bin op-swap settlement-p2pkh-output op-cat
    op-hash256 12 32 trailer-field op-equalverify
    op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;
