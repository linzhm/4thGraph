REQUIRE namespace-five.fth
bytes-param: money-free-hash 32 ;
bytes-param: moneygod-free-hash 32 ;

( Select the complete Free by the actual child state. Keep the legacy
  five-character fixture for unrelated edges. No caller-supplied label. )
: named-rebuild ( script -- script )
    namespace-ordinal op-2dup namespace-parent namespace-path-output
    op-rot op-rot namespace-child
    op-dup 37 bsv-num op-split op-nip
    op-dup bytes-hex 6d6f6e6579 bsv-push op-equal
    op-if op-drop money-free-hash bsv-push
    op-else bytes-hex 6d6f6e6579676f64 bsv-push op-equal
        op-if moneygod-free-hash bsv-push
        op-else namespace-free-hash bsv-push op-endif
    op-endif
    op-swap namespace-path-output op-swap op-rot
    bytes-hex 2d bsv-push op-equal
    op-if op-drop op-cat op-swap op-0 op-equalverify
    op-else op-3 op-pick op-hash256 op-equalverify op-cat op-cat op-endif
    op-hash256 12 32 trailer-field op-equalverify
;

: named-path ( script -- script )
    op-depth 5 bsv-num op-numequalverify op-swap op-toaltstack
    namespace-context
    op-size 41 bsv-num op-lessthan
    op-if
        namespace-ordinal op-2dup namespace-parent namespace-path-output
        op-rot op-rot namespace-child namespace-path-output
        op-swap op-drop op-cat op-swap op-0 op-equalverify
        op-hash256 12 32 trailer-field op-equalverify
    op-else named-rebuild op-endif
    op-2drop op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;
