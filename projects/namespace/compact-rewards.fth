( Alternative tail of direct_auction_weights.fth, for offline comparison only. )
: direct-reward-step ( script -- script )
    ( Runtime: limit head tail pot total prefix paid outputs remaining. )
    op-size op-if
        28 bsv-num op-split op-toaltstack
        20 bsv-num op-split
        ( Exactly eight LE bytes. A set sign bit would exceed MAX_QUOTE )
        ( unsigned, and is nonpositive signed, including negative zero. )
        op-bin2num op-dup op-1 op-11 op-pick op-within op-verify
        op-4 op-roll op-add
        op-dup op-6 op-pick op-mul op-5 op-pick op-div
        op-dup op-5 op-roll op-sub
        ( Runtime: limit head tail pot total outputs payee prefixAfter paidAfter reward. )
        op-ifdup op-if
            op-8 op-num2bin op-3 op-roll
            op-8 op-pick op-swap op-cat op-7 op-pick op-cat op-cat
            op-3 op-roll op-swap op-cat
        op-else
            op-2swap op-drop
        op-endif
        op-fromaltstack
    op-endif
;

: direct-append-rewards ( script -- script )
    ( Preserve any lower caller stack. Share constants across all rows. )
    op-toaltstack op-toaltstack op-toaltstack op-toaltstack
    direct-max-quote 1 + bsv-num bytes-hex 1976a914 bsv-push bytes-hex 88ac bsv-push
    op-fromaltstack op-fromaltstack op-fromaltstack op-fromaltstack
    direct-authenticate
    op-2 op-pick op-dup op-0 op-greaterthanorequal op-verify
    direct-max-quote bsv-num op-lessthanorequal op-verify
    op-over 32 8 direct-field direct-uint op-rot op-drop
    op-rot op-swap op-0 op-0 op-5 op-roll op-5 op-roll
    bsv-empty direct-reward-step bsv-compact-stack
    dup direct-reward-steps-0 bsv-repeat-code rot swap bsv-cat-code swap
    dup direct-reward-steps-1 bsv-repeat-code rot swap bsv-cat-code swap
    direct-reward-steps-2 bsv-repeat-code bsv-cat-code
    op-size op-0 op-numequalverify op-drop op-toaltstack
    op-rot op-rot op-numequalverify op-numequalverify
    op-2drop op-drop op-fromaltstack
;
