( A descriptor is a SHA256 hash followed by a little-endian total weight. )

: auction-weights-field ( script cell cell -- script )
    rot rot bsv-num op-split op-nip swap bsv-num op-split op-drop
;

: auction-weights-uint ( script -- script )
    bytes-hex 00 bsv-push op-cat op-bin2num
;

: auction-weights-leaf ( script -- script )
    ( Runtime: key20 weightLE8 -- leafDesc40. )
    op-size 8 bsv-num op-numequalverify
    op-over op-size 20 bsv-num op-numequalverify op-drop
    op-dup auction-weights-uint
    op-dup 2100000000000000 bsv-num op-lessthanorequal op-verify
    op-0 op-numequal
    op-if
        op-2drop
        bytes-hex 883113f4f85b253d093b01b90c8d36423ac1dfcfa816090bd019d6a9ca17332d0000000000000000 bsv-push
    op-else
        op-tuck op-cat
        bytes-hex 594e532f7765696768742f6c6561662f763100 bsv-push op-swap op-cat op-sha256
        op-swap op-cat
    op-endif
;

: auction-weights-node-domain ( script -- script )
    bytes-hex 594e532f7765696768742f6e6f64652f763100 bsv-push
;

: auction-weights-parent ( script -- script )
    ( Runtime: leftDesc40 rightDesc40 nodeDomain -- parentDesc40. )
    op-toaltstack
    op-cat op-dup 32 8 auction-weights-field auction-weights-uint
    op-over 72 8 auction-weights-field auction-weights-uint op-add
    op-8 op-num2bin op-swap
    op-fromaltstack op-swap op-cat op-sha256
    op-swap op-cat
;

: auction-weights-bound ( script -- script )
    op-dup 32 8 auction-weights-field auction-weights-uint
    739200000000000000 bsv-num op-lessthanorequal op-verify
;

: auction-weights-branch ( script -- script )
    ( Runtime: leftDesc40 rightDesc40 -- parentDesc40. )
    op-size 40 bsv-num op-numequalverify
    op-over op-size 40 bsv-num op-numequalverify op-drop
    auction-weights-node-domain auction-weights-parent auction-weights-bound
;

: auction-weights-step ( script -- script )
    ( Runtime: approvedOld nodeDomain proofRemaining newNode oldNode keyBits -- same at next level. )
    op-3 op-roll 40 bsv-num op-split op-toaltstack
    op-swap op-dup op-2 op-div op-toaltstack op-2 op-mod
    op-2 op-pick op-2 op-pick op-2 op-pick op-if op-swap op-endif
    op-6 op-pick auction-weights-parent op-toaltstack
    op-2 op-roll op-drop op-if op-swap op-endif
    op-2 op-pick auction-weights-parent
    op-fromaltstack op-fromaltstack op-fromaltstack
    op-3 op-roll op-3 op-roll op-3 op-roll
;

: auction-weights-update ( script -- script )
    ( Runtime: oldDesc40 oldWeightLE8 key20 newQuoteLE8 proof6400 -- newDesc40. )
    op-size 6400 bsv-num op-numequalverify
    op-over op-size 8 bsv-num op-numequalverify op-drop
    op-4 op-pick op-size 40 bsv-num op-numequalverify op-drop

    op-over auction-weights-uint op-dup op-0 op-greaterthan op-verify
    op-dup 2100000000000000 bsv-num op-lessthanorequal op-verify
    op-4 op-pick auction-weights-uint op-max op-8 op-num2bin
    op-3 op-pick op-swap auction-weights-leaf
    op-3 op-pick op-5 op-pick auction-weights-leaf
    op-4 op-roll auction-weights-uint
    op-5 op-roll op-drop op-4 op-roll op-drop
    auction-weights-node-domain op-4 op-roll op-4 op-roll op-4 op-roll op-4 op-roll

    160 0 do auction-weights-step loop
    op-drop op-4 op-roll op-equalverify op-nip op-nip
    ( All sums are nonnegative and the updated leaf weight can only increase. )
    auction-weights-bound
;
