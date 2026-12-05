REQUIRE ../../p2pkh-r1/forth/r1-baseline.fth

: p2pk-r1-signature ( script -- script )
    ( Runtime: preimage signature inverse companion-selector. )
    r1-save-selector-and-inverse
    op-0 op-rot op-rot ( Keep the preimage at the shared binding words' expected depth. )
    r1-select-authorization r1-check-type
    op-depth 3 bsv-num op-numequalverify
    op-size 64 bsv-num op-numequalverify
    r1-save-authorization-digest
    32 bsv-num op-split r1-uint256be op-toaltstack r1-uint256be op-toaltstack
    op-2drop
    r1-field op-fromaltstack op-fromaltstack op-fromaltstack
;

: p2pk-r1-scalars ( script -- script )
    ( Runtime: p r s z -- p 3b r. Leave u=z/s and v=r/s on the altstack. )
    op-2 op-pick op-1 r1-n op-within op-verify
    op-1 op-pick op-1 r1-n op-within op-verify
    op-fromaltstack op-fromaltstack op-fromaltstack
    op-swap op-toaltstack op-swap op-toaltstack
    op-dup op-1 r1-n op-within op-verify
    op-dup 3 bsv-num op-pick op-mul r1-n op-mod op-1 op-numequalverify
    op-dup op-2 op-pick op-mul r1-n op-mod op-toaltstack
    3 bsv-num op-pick op-mul r1-n op-mod op-toaltstack
    op-2drop r1-b3 op-swap
;

: p2pk-r1-before ( script -- script )
    p2pk-r1-signature p2pk-r1-scalars
;

: p2pk-r1-after ( script -- script )
    r1-baseline-check-x r1-bind-transaction
;

: p2pk-r1-lock ( script -- script )
    p2pk-r1-before p256.fixed-mul2 p2pk-r1-after
;
