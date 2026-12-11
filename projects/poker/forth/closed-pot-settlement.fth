REQUIRE holdem-rank-script.fth
REQUIRE cash-payment.fth

\ The funding transition approves the fixed-width plan produced at round close.
bytes-param: closed-cash-plan 320 ;
bytes-param: closed-cash-payees 150 ;
bytes-param: closed-cash-hand 32 ;
bytes-param: closed-cash-cards-hash 32 ;

: closed-cash-cell ( cell -- cell ) closed-cash-plan swap 8 bytes-slice 0 cash-read-amount ;
: closed-cash-seats ( -- cell ) 0 closed-cash-cell ;
: closed-cash-pot-count ( -- cell ) 24 closed-cash-cell ;
: closed-cash-live ( cell -- cell ) 1 swap lshift 16 closed-cash-cell and ;
: closed-cash-retained ( cell -- cell ) 24 * 40 + closed-cash-cell ;
: closed-cash-pot-value ( cell -- cell ) 24 * 184 + closed-cash-cell ;
: closed-cash-cohort ( cell -- cell ) 24 * 192 + closed-cash-cell ;
: closed-cash-eligible ( cell cell -- cell ) closed-cash-cohort swap 1 swap lshift and ;
: closed-cash-card-count ( -- cell ) closed-cash-seats 2 * 5 + ;

: closed-cash-value ( -- cell )
    0 6 0 do
        i closed-cash-seats < if i closed-cash-retained + then
        i closed-cash-pot-count < if i closed-cash-pot-value + then
    loop ;

: closed-cash-present ( cell -- cell )
    dup 5 < if drop 1 else 5 - 2 / closed-cash-live then ;

: closed-cash-distinct ( script cell -- script ) { code first }
    code 17 0 do first i < i closed-cash-card-count < and i closed-cash-present 0<> and if
        op-dup first 1 poker-read-bytes op-over i 1 poker-read-bytes op-equal op-not op-verify
    then loop ;

: closed-cash-authenticate-cards ( script -- script )
    op-size closed-cash-card-count bsv-num op-numequalverify
    op-dup closed-cash-hand bsv-push op-swap op-cat op-sha256
    closed-cash-cards-hash bsv-push op-equalverify
    17 0 do i closed-cash-card-count < if
        i closed-cash-present if
            op-dup i rank-card 52 bsv-num op-lessthan op-verify i closed-cash-distinct
        else
            op-dup i 1 poker-read-bytes bytes-hex ff bsv-push op-equalverify
        then
    then loop ;

: closed-cash-clockwise ( cell -- cell )
    8 closed-cash-cell - closed-cash-seats + 1- closed-cash-seats mod ;

: closed-cash-best ( script cell -- script ) { code pot }
    code op-0 6 0 do i pot closed-cash-eligible if 8 i - script-pick-depth op-max then loop ;

: closed-cash-winner-count ( script cell cell -- script ) { code pot seat }
    code op-0 op-0 6 0 do i pot closed-cash-eligible if
        10 i - i closed-cash-clockwise seat closed-cash-clockwise < cash-tally-winner
    then loop ;

: closed-cash-add-pot ( script cell cell -- script ) { code pot seat }
    code seat pot closed-cash-eligible if
        pot closed-cash-best
        8 seat - script-pick-depth op-over op-numequal op-if
            pot seat closed-cash-winner-count pot closed-cash-pot-value cash-add-ranked-share
        op-else
            op-drop
        op-endif
    then ;

: closed-cash-payment ( script cell -- script ) { code seat }
    code seat closed-cash-retained bsv-num
    6 0 do i closed-cash-pot-count < if i seat closed-cash-add-pot then loop
    op-dup op-if
        op-8 op-num2bin
        bytes-hex 19 closed-cash-payees seat 25 * 25 bytes-slice bytes-cat bsv-push op-cat op-cat
    op-else op-drop op-endif ;

bsv-effect: closed-cash-guard -- script ;
: closed-cash-guard bsv-empty closed-cash-value cash-output-context cash-assert-outputs ;

bsv-effect: closed-cash-settle -- script ;
: closed-cash-settle
    ( Preimage, fee outpoint, authenticated board and ordered hole cards. )
    bsv-empty op-depth op-3 op-numequalverify closed-cash-authenticate-cards
    6 0 do i closed-cash-live if i hold-em-rank-seat else op-0 then loop
    op-6 op-roll op-drop op-0
    6 0 do i closed-cash-seats < if i closed-cash-payment then loop
    op-hash256 op-toaltstack op-2drop op-2drop op-2drop
    op-codeseparator closed-cash-guard bsv-cat-code ;
