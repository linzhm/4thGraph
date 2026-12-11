REQUIRE poker-spend.fth
REQUIRE stdlib/script-fragments.fth
REQUIRE holdem-ranking-profile.fth

\ Cards use the same suit-major 0–51 encoding as showdown.fth. The Script
\ rank has different bytes from the WASM rank, with the same total ordering.
: rank-weight-table ( -- bytes )
    bytes-hex 0100000000
    13 1 do 1 i 3 * lshift 5 cell>le-bytes bytes-cat loop ;

: count-weight-table ( -- bytes )
    bytes-hex 00000000000000
    4 0 do 1 i 16 * lshift 7 cell>le-bytes bytes-cat loop ;

: rank-card ( script cell -- script ) { code location }
    code location 1 poker-read-bytes script-le-unsigned ;

: rank-count-add ( script cell -- script ) { code location }
    ( hand current-histogram -> hand updated-histogram )
    code op-over location rank-card 13 bsv-num op-mod
    holdem-compact-ranking? if
        \ Place bit k = 3 * rank at big-endian offset 32 - k + 2 * (k mod 8).
        \ BIN2NUM then reads the five bytes as the original little-endian weight.
        op-3 op-mul op-dup op-8 op-mod op-dup op-add op-swap op-sub 32 bsv-num op-add
        bytes-hex 0000000001 bsv-push op-swap op-lshift op-bin2num
    else
        rank-weight-table bsv-push op-swap op-5 op-mul op-split op-nip
        op-5 op-split op-drop op-bin2num
    then op-add ;

: rank-flush-add ( script cell -- script ) { code location }
    ( hand histogram first-suit flush-flag -> hand histogram first-suit updated-flag )
    code op-3 op-pick location rank-card 13 bsv-num op-div
    op-2 op-pick op-numequal op-booland ;

: rank-straight-test ( script cell cell -- script ) { code mask high }
    code op-over mask bsv-num op-numequal high bsv-num op-mul op-add ;

: rank-straight ( script -- script )
    ( histogram -> histogram straight-high or zero )
    op-0 10 1 do
        4681 i 1- 3 * lshift i 5 + rank-straight-test
    loop
    68719477321 5 rank-straight-test ;

: rank-priority-add ( script cell -- script ) { code rank }
    \ A bucket stores a rank mask and the number of ranks at that multiplicity.
    code op-over 1 rank 3 * lshift bsv-num op-div op-8 op-mod
    holdem-compact-ranking? if
        \ Count c places its weight in little-endian byte 2 * (c - 1).
        \ At c = 0 the shift clears the seven-byte mask.
        op-16 op-mul 64 bsv-num op-swap op-sub
        bytes-hex 00000000000001 bsv-push op-swap op-lshift op-bin2num
    else
        count-weight-table bsv-push op-swap 7 bsv-num op-mul op-split op-nip
        7 bsv-num op-split op-drop op-bin2num
    then
    8192 1 rank lshift + bsv-num op-mul op-add ;

: rank-priority ( script -- script )
    op-0 13 0 do i rank-priority-add loop op-nip ;

: rank-bucket ( script cell -- script ) { code bucket }
    code 1 bucket 16 * lshift bsv-num op-div 65536 bsv-num op-mod ;

: rank-category ( script -- script )
    ( packed-groups flush -> packed-groups category; straight already handled. )
    op-over 3 rank-bucket op-if
        op-drop 7 bsv-num
    op-else
        op-over 2 rank-bucket op-0 op-greaterthan
        op-2 op-pick 1 rank-bucket op-dup 8192 bsv-num op-greaterthanorequal
        op-2 op-pick op-booland op-if
            op-2drop op-drop op-6
        op-else
            op-2 op-roll op-if
                op-2drop op-5
            op-else
                op-swap op-if
                    op-drop op-3
                op-else
                    8192 bsv-num op-div
                op-endif
            op-endif
        op-endif
    op-endif ;

: rank-encode ( script -- script )
    ( histogram flush -> score )
    op-swap rank-straight op-dup op-if
        op-swap op-drop op-swap op-4 op-mul op-4 op-add
    op-else
        op-drop rank-priority op-swap rank-category
    op-endif
    bytes-hex 000000000000000001 bsv-push op-mul op-add ;

: rank-five ( script cell cell -- script ) { code skip-first skip-second }
    code op-0
    7 0 do i skip-first <> i skip-second <> and if i rank-count-add then loop
    op-over
    0 skip-first = if 1 skip-second = if 2 else 1 then else 0 then rank-card
    13 bsv-num op-div op-1
    7 0 do i skip-first <> i skip-second <> and if i rank-flush-add then loop
    op-nip rank-encode ;

: rank-omit-first ( script cell -- script ) { code first }
    code 7 0 do first i < if op-over first i rank-five op-nip op-max then loop ;

: rank-best-seven-body ( script -- script )
    ( Seven canonical card bytes -> best five-card score. )
    op-0 6 0 do i rank-omit-first loop op-nip ;

: rank-best-seven ( script -- script )
    holdem-compact-ranking? if
        bsv-empty rank-best-seven-body bsv-compact-stack bsv-cat-code
    else
        rank-best-seven-body
    then ;

: hold-em-distinct-from ( script cell -- script ) { code first }
    code 11 0 do first i < if
        op-dup first 1 poker-read-bytes op-over i 1 poker-read-bytes op-equal op-not op-verify
    then loop ;

: hold-em-canonical-showdown ( script -- script )
    ( Reject repeated cards or invalid hand bytes, for five board and six hole cards. )
    op-size 11 bsv-num op-numequalverify
    11 0 do
        op-dup i rank-card 52 bsv-num op-lessthan op-verify
        i hold-em-distinct-from
    loop ;

: hold-em-rank-seat ( script cell -- script ) { code seat }
    code seat script-pick-depth op-dup 0 5 poker-read-bytes
    op-swap seat 2 * 5 + 2 poker-read-bytes op-cat rank-best-seven ;
