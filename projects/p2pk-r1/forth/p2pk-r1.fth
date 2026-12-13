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

: p2pk-r1-expand-bip143 ( script -- script )
    ( One item contains outpoint, hashOutputs, amount, signature and inverse. )
    op-depth op-1 op-numequal op-if
        op-size 96 bsv-num op-sub op-split 64 bsv-num op-split
        op-toaltstack op-toaltstack
        36 bsv-num op-split 32 bsv-num op-split
        op-dup op-bin2num op-tuck op-equalverify
        op-8 op-num2bin op-swap op-toaltstack op-toaltstack
        ( Build the BIP143 ALL preimage for the one-input version-2 profile. )
        op-dup op-hash256 op-2 op-4 op-num2bin op-swap op-cat
        bytes-hex ffffffff bsv-push op-hash256 op-cat op-swap op-cat
        bytes-hex 0268ac bsv-push op-cat op-fromaltstack op-cat
        bytes-hex ffffffff bsv-push op-cat op-fromaltstack op-cat
        bytes-hex 0000000041000000 bsv-push op-cat
        op-fromaltstack op-fromaltstack op-0
    op-endif
;

: p2pk-r1-compact-lock ( script -- script )
    p2pk-r1-expand-bip143 p2pk-r1-lock
;
