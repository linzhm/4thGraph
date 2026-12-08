REQUIRE paired.fth

( Path state is 37 one-use branch flags followed by the canonical ASCII prefix. )
( Witness: sponsor outpoint, branch ordinal, serialized Free or empty, ALL preimage. )
bytes-param: namespace-path-amount 8 ;
bytes-param: namespace-alphabet 37 ;
bytes-param: namespace-empty-mask 37 ;
bytes-param: namespace-free-hash 32 ;

: namespace-context ( script -- script )
    ( Stack: sponsor ordinal free state. Alt: authenticated preimage candidate. )
    op-size 37 bsv-num 100 bsv-num op-within op-verify
    op-3 op-pick op-size 36 bsv-num op-numequalverify
    68 36 preimage-field op-2dup op-equal op-not op-verify
    op-swap op-cat op-hash256 4 32 preimage-field op-equalverify
    36 32 preimage-field bytes-hex ffffffffffffffff bsv-push op-hash256 op-equalverify
    0 4 preimage-field bytes-hex 02000000 bsv-push op-equalverify
    0 8 trailer-field namespace-path-amount bsv-push op-equalverify
    44 4 trailer-field bytes-hex 00000000 bsv-push op-equalverify
    48 4 trailer-field bytes-hex 41000000 bsv-push op-equalverify
;

: namespace-ordinal ( script -- script )
    op-2 op-pick op-size op-1 op-lessthanorequal op-verify op-bin2num
    op-dup op-0 37 bsv-num op-within op-verify
;

: namespace-parent ( script -- script )
    ( Stack suffix: old state, ordinal -- successor state. )
    op-split op-1 op-split op-swap bytes-hex 00 bsv-push op-equalverify
    bytes-hex 01 bsv-push op-swap op-cat op-cat
;

: namespace-child ( script -- script )
    ( Stack suffix: old state, ordinal -- character, child state. )
    namespace-alphabet bsv-push op-swap op-split op-nip op-1 op-split op-drop
    op-over op-size op-nip op-dup 37 bsv-num op-numequal
    op-swap 99 bsv-num op-numequal op-boolor
    op-if op-dup bytes-hex 2d bsv-push op-equal op-not op-verify op-endif
    op-tuck op-swap 37 bsv-num op-split op-nip op-swap op-cat
    namespace-empty-mask bsv-push op-swap op-cat
;

: namespace-path-output ( script -- script )
    ( Serialize the exact successor lock, including its canonical state push. )
    op-size op-dup 76 bsv-num op-lessthan
    op-if pels-script-size
    op-else pels-script-size bytes-hex 4c bsv-push op-swap op-cat op-endif
    op-swap op-cat bytes-hex ab bsv-push op-cat script-code op-cat
    op-size pels-script-size op-swap op-cat namespace-path-amount bsv-push op-swap op-cat
;

: namespace-rebuild ( script -- script )
    namespace-ordinal op-2dup namespace-parent namespace-path-output
    op-rot op-rot namespace-child namespace-path-output
    op-swap bytes-hex 2d bsv-push op-equal
    op-if
        op-cat op-swap op-0 op-equalverify
    op-else
        op-cat op-over op-hash256 namespace-free-hash bsv-push op-equalverify op-cat
    op-endif
    op-hash256 12 32 trailer-field op-equalverify
;

: namespace-path ( script -- script )
    op-depth 5 bsv-num op-numequalverify op-swap op-toaltstack
    namespace-context namespace-rebuild op-2drop
    op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;
