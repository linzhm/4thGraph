REQUIRE holdem-rank-script.fth

bytes-param: cash-hand 32 ;
bytes-param: cash-board 5 ;
bytes-param: cash-openings 96 ;
bytes-param: cash-settle-hash 32 ;
bytes-param: cash-stacks 24 ;
bytes-param: cash-contributions 24 ;
bytes-param: cash-button 1 ;
bytes-param: cash-payees 75 ;

: cash-read-amount ( bytes cell -- cell ) { values seat }
    0 8 0 do values seat 8 * i + 1 bytes-slice byte>cell i 8 * lshift or loop ;

: cash-stack ( cell -- cell ) cash-stacks swap cash-read-amount ;
: cash-wager ( cell -- cell ) cash-contributions swap cash-read-amount ;
: cash-value ( -- cell ) 0 cash-stack 1 cash-stack + 2 cash-stack + ;

: cash-clockwise ( cell -- cell ) cash-button byte>cell - 2 + 3 mod ;

: cash-funding-context ( script -- script )
    ( Preimage fee-outpoint -> authenticated BIP143 trailer. )
    op-over poker-preimage-check op-0 op-0 poker-check-game-and-fee op-2drop
    op-size 52 bsv-num op-sub op-split op-nip pels-assert-all
    op-dup 44 4 poker-read-bytes bytes-hex 00000000 bsv-push op-equalverify
    op-dup 0 12 poker-read-bytes cash-value 8 cell>le-bytes
    bytes-hex feffffff bytes-cat bsv-push op-equalverify ;

: cash-assert-outputs ( script -- script )
    ( Expected hashOutputs on altstack. )
    pels-save-output-hash op-drop op-fromaltstack op-fromaltstack op-equalverify op-1 ;

: cash-open-seat ( script cell -- script ) { code seat }
    \ Append two hole-card bytes after verifying the 32-byte salted opening.
    code op-size 34 bsv-num op-numequalverify
    op-dup cash-hand seat 1 cell>le-bytes bytes-cat bsv-push op-swap op-cat op-sha256
    cash-openings seat 32 * 32 bytes-slice bsv-push op-equalverify
    0 2 poker-read-bytes op-cat ;

bsv-effect: cash-showdown -- script ;
: cash-showdown
    ( preimage fee-outpoint settle-code C-opening B-opening A-opening )
    bsv-empty op-depth op-6 op-numequalverify
    cash-board bsv-push 3 0 do op-swap i cash-open-seat loop
    hold-em-canonical-showdown
    cash-hand bsv-push op-swap op-cat
    bytes-hex 2b bsv-push op-swap op-cat op-swap
    op-dup op-sha256 cash-settle-hash bsv-push op-equalverify op-cat
    op-size pels-script-size op-swap op-cat
    cash-value 8 cell>le-bytes bsv-push op-swap op-cat op-hash256 op-toaltstack
    cash-funding-context cash-assert-outputs ;

: cash-rank-seat ( script cell -- script ) { code seat }
    code seat script-pick-depth op-dup 0 5 poker-read-bytes
    op-swap seat 2 * 5 + 2 poker-read-bytes op-cat rank-best-seven ;

: cash-tier-size ( cell cell -- cell ) { low high }
    0 3 0 do i cash-wager high min low - 0 max + loop ;

: cash-next-tier ( cell -- cell ) { floor }
    2100000000000001 3 0 do i cash-wager dup floor > if min else drop then loop ;

: cash-best-for-tier ( script cell -- script ) { code cap }
    code op-0 3 0 do
        i cash-wager cap >= if 5 i - script-pick-depth op-max then
    loop ;

: cash-count-winners ( script cell cell -- script ) { code cap seat }
    ( Count the winners and those clockwise earlier than the paid seat. )
    code op-0 op-0
    3 0 do
        i cash-wager cap >= if
            7 i - script-pick-depth op-3 op-pick op-numequal
            i cash-clockwise seat cash-clockwise < if
                op-tuck op-add op-toaltstack op-add op-fromaltstack
            else
                op-rot op-add op-swap
            then
        then
    loop ;

: cash-add-tier ( script cell cell cell -- script ) { code low cap seat }
    code seat cash-wager cap >= if
        cap cash-best-for-tier
        5 seat - script-pick-depth op-over op-numequal op-if
            cap seat cash-count-winners
            low cap cash-tier-size bsv-num op-2 op-pick op-mod op-lessthan
            low cap cash-tier-size bsv-num op-2 op-pick op-div op-add
            op-nip op-nip op-add
        op-else
            op-drop
        op-endif
    then ;

: cash-advance-tier ( script cell cell cell -- script cell ) { code low cap seat }
    code low cap seat cash-add-tier cap ;

: cash-seat-payment ( script cell cell -- script ) { code seat floor }
    code seat cash-stack seat cash-wager - bsv-num
    3 0 do
        floor cash-next-tier dup 2100000000000000 <= if
            floor swap seat cash-advance-tier to floor
        else drop then
    loop
    op-dup op-if
        op-8 op-num2bin
        bytes-hex 19 cash-payees seat 25 * 25 bytes-slice bytes-cat bsv-push op-cat op-cat
    op-else
        op-drop
    op-endif ;

bsv-effect: cash-settle-guard -- script ;
: cash-settle-guard bsv-empty cash-funding-context cash-assert-outputs ;

bsv-effect: cash-settle -- script ;
: cash-settle
    \ The lock prefix pushes the hand ID, board and hole cards in seat order.
    bsv-empty op-depth op-3 op-numequalverify
    op-dup 0 32 poker-read-bytes cash-hand bsv-push op-equalverify
    32 11 poker-read-bytes hold-em-canonical-showdown
    3 0 do i cash-rank-seat loop
    op-3 op-roll op-drop op-0
    3 0 do i 0 cash-seat-payment loop
    op-hash256 op-toaltstack op-2drop op-drop
    op-codeseparator cash-settle-guard bsv-cat-code ;
