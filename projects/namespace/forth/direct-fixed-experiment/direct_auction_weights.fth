( Rows are payee20 || weightLE8, ordered by unsigned little-endian payee. )
( An approved old descriptor comes from the empty table or a valid preceding update. )

: direct-field ( script cell cell -- script )
    rot rot bsv-num op-split op-nip swap bsv-num op-split op-drop
;

: direct-uint ( script -- script )
    bytes-hex 00 bsv-push op-cat op-bin2num
;

: direct-positive-weight ( script -- script )
    direct-uint op-dup op-0 op-greaterthan op-verify
    op-dup direct-max-quote bsv-num op-lessthanorequal op-verify
;

: direct-empty-descriptor ( script -- script )
    bytes-hex e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b8550000000000000000 bsv-push
;

: direct-authenticate ( script -- script )
    ( Runtime: oldDesc40 table -- oldDesc40 table. )
    op-size direct-max-table-bytes bsv-num op-lessthanorequal op-verify
    op-size 28 bsv-num op-mod op-0 op-numequalverify
    op-over op-size 40 bsv-num op-numequalverify op-drop
    op-dup op-sha256 op-2 op-pick 0 32 direct-field op-equalverify
    op-over 32 8 direct-field direct-uint
    op-dup direct-max-total-weight bsv-num op-lessthanorequal op-verify
    op-over op-size op-nip op-0 op-numequal op-swap op-0 op-numequal op-equalverify
;

: direct-last-key ( script -- script )
    ( Runtime: a nonempty row-aligned table prefix -- last key as a number. )
    op-size 28 bsv-num op-sub op-split op-nip 0 20 direct-field direct-uint
;

: direct-update ( script -- script )
    ( Runtime: oldDesc40 table key20 newQuoteLE8 byteOffsetLE2 -- newDesc40. )
    op-size 2 bsv-num op-numequalverify
    op-over op-size 8 bsv-num op-numequalverify direct-positive-weight op-drop
    op-2 op-pick op-size 20 bsv-num op-numequalverify op-drop
    op-4 op-pick op-4 op-pick direct-authenticate op-2drop

    op-3 op-roll op-swap direct-uint
    op-dup 28 bsv-num op-mod op-0 op-numequalverify op-split
    ( Runtime: oldDesc key quote leftRows rightRows. )
    op-size op-0 op-numnotequal
    op-if op-dup 0 20 direct-field op-4 op-pick op-equal
    op-else op-0 op-endif
    op-if
        28 bsv-num op-split op-swap 20 8 direct-field direct-positive-weight
        op-3 op-pick direct-uint op-over op-greaterthan op-verify
    op-else
        op-over op-size op-nip op-0 op-numnotequal
        op-if op-over direct-last-key op-4 op-pick direct-uint op-lessthan op-verify op-endif
        op-size op-0 op-numnotequal
        op-if op-dup 0 20 direct-field direct-uint op-4 op-pick direct-uint op-greaterthan op-verify op-endif
        op-0
    op-endif
    ( Runtime: oldDesc key quote leftRows remainingRightRows oldWeight. )
    op-5 op-roll 32 8 direct-field direct-uint op-swap op-sub
    op-dup op-0 op-greaterthanorequal op-verify
    op-3 op-pick direct-uint op-add
    op-dup direct-max-total-weight bsv-num op-lessthanorequal op-verify op-8 op-num2bin op-toaltstack
    op-2swap op-cat op-2 op-roll op-swap op-cat op-swap op-cat
    op-size direct-max-table-bytes bsv-num op-lessthanorequal op-verify
    op-sha256 op-fromaltstack op-cat
;

: direct-payee-output ( script -- script )
    ( Runtime: amountLE8 payee20 -- serialized P2PKH output. )
    bytes-hex 1976a914 bsv-push op-swap op-cat
    bytes-hex 88ac bsv-push op-cat op-cat
;

: direct-reward-step ( script -- script )
    ( Runtime: pot total prefix paid outputs remaining -- same, advancing one row. )
    op-size op-0 op-numnotequal
    op-if
        28 bsv-num op-split op-toaltstack
        20 bsv-num op-split direct-positive-weight
        op-4 op-roll op-add
        op-dup op-6 op-pick op-mul op-5 op-pick op-div
        op-dup op-5 op-roll op-sub
        ( Runtime: pot total outputs payee prefixAfter paidAfter reward. )
        op-dup op-0 op-numequal
        op-if op-drop op-2 op-roll op-drop op-2 op-roll
        op-else
            op-8 op-num2bin op-3 op-roll direct-payee-output
            op-3 op-roll op-swap op-cat
        op-endif
        op-fromaltstack
    op-endif
;

: direct-append-rewards ( script -- script )
    ( Runtime: outputs pot oldDesc40 table -- outputs with each positive interval appended. )
    direct-authenticate
    op-2 op-pick op-dup op-0 op-greaterthanorequal op-verify
    direct-max-quote bsv-num op-lessthanorequal op-verify
    op-over 32 8 direct-field direct-uint op-2 op-roll op-drop
    op-2 op-roll op-swap op-0 op-0 op-5 op-roll op-5 op-roll
    bsv-empty direct-reward-step
    dup direct-reward-steps-0 bsv-repeat-code rot swap bsv-cat-code swap
    dup direct-reward-steps-1 bsv-repeat-code rot swap bsv-cat-code swap
    direct-reward-steps-2 bsv-repeat-code bsv-cat-code
    op-size op-0 op-numequalverify op-drop op-toaltstack
    op-2 op-roll op-2 op-roll op-numequalverify op-numequalverify
    op-fromaltstack
;
