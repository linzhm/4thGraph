REQUIRE namespace-path.fth

( Only a parent with at least four prefix bytes may issue a Free. )
: five-path ( script -- script )
    op-depth 5 bsv-num op-numequalverify op-swap op-toaltstack
    namespace-context
    op-size 41 bsv-num op-lessthan
    op-if
        namespace-ordinal op-2dup namespace-parent namespace-path-output
        op-rot op-rot namespace-child namespace-path-output
        op-swap op-drop op-cat op-swap op-0 op-equalverify
        op-hash256 12 32 trailer-field op-equalverify
    op-else namespace-rebuild op-endif
    op-2drop op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
;
