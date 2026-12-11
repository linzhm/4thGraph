REQUIRE poker-spend.fth
REQUIRE stdlib/script-fragments.fth

: cash-read-amount ( bytes cell -- cell ) { values seat }
    0 8 0 do values seat 8 * i + 1 bytes-slice byte>cell i 8 * lshift or loop ;

: cash-output-context ( script cell -- script ) { code value }
    ( Preimage fee-outpoint -> authenticated BIP143 trailer. )
    code op-over poker-preimage-check op-0 op-0 poker-check-game-and-fee op-2drop
    op-size 52 bsv-num op-sub op-split op-nip pels-assert-all
    op-dup 44 4 poker-read-bytes bytes-hex 00000000 bsv-push op-equalverify
    op-dup 0 12 poker-read-bytes value 8 cell>le-bytes
    bytes-hex feffffff bytes-cat bsv-push op-equalverify ;

: cash-assert-outputs ( script -- script )
    ( Expected hashOutputs on altstack. )
    pels-save-output-hash op-drop op-fromaltstack op-fromaltstack op-equalverify op-1 ;

: cash-tally-winner ( script cell cell -- script ) { code rank-depth earlier }
    code rank-depth script-pick-depth op-3 op-pick op-numequal
    earlier if
        op-tuck op-add op-toaltstack op-add op-fromaltstack
    else
        op-rot op-add op-swap
    then ;

: cash-add-ranked-share ( script cell -- script ) { code amount }
    ( Payout, best, winner count, earlier winners -> updated payout. )
    code amount bsv-num op-2 op-pick op-mod op-lessthan
    amount bsv-num op-2 op-pick op-div op-add
    op-nip op-nip op-add ;
