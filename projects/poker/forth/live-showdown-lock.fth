REQUIRE river-lock.fth
REQUIRE holdem-rank-script.fth

bytes-param: showdown-proof-descriptions 768 ;
bytes-param: showdown-proof-index 1 ;
bytes-param: showdown-payees 150 ;
bytes-param: showdown-wait-hash 32 ;
bytes-param: river-betting-hash 32 ;

: showdown-commitment-prefix ( -- bytes ) bytes-hex 0000000000000000fd9101006a4d8c01 ;

bsv-effect: showdown-proof-guard -- script ;
: showdown-proof-guard
    bsv-empty showdown-commitment-prefix 16 412
    showdown-proof-index byte>cell 2 / 32 * 28 + poker-assert-shard-output
    op-over op-size 36 bsv-num op-numequalverify op-drop
    op-dup 68 36 poker-read-bytes 32 bsv-num op-split
    showdown-proof-index byte>cell 4 cell>le-bytes bsv-push op-equalverify
    op-swap op-toaltstack 24 0 poker-ordered-inputs
    op-fromaltstack 4 32 poker-read-bytes op-equalverify op-1 ;

bsv-effect: showdown-proof-code -- script ;
: showdown-proof-code
    bsv-empty op-depth op-5 op-numequalverify op-toaltstack
    op-3 op-roll op-toaltstack op-2 op-roll op-toaltstack op-swap op-toaltstack
    0 showdown-proof-index byte>cell 2 mod shard-width * flop-shard-card
    op-fromaltstack op-fromaltstack op-fromaltstack op-fromaltstack op-rot op-rot
    op-codeseparator showdown-proof-guard bsv-cat-code ;

: showdown-proof-parent ( script -- script )
    ( Preimage, fee outpoint, prefix, packed descriptions -> authenticated preimage fields. )
    op-3 op-pick 68 36 poker-read-bytes op-rot op-rot
    op-swap 24 board-assert-proof-prefix op-swap
    24 0 do
        op-4 op-split op-swap script-le-unsigned op-split
        op-toaltstack op-2 op-pick showdown-proof-descriptions i 32 * 32 bytes-slice board-prepared-output
        op-cat op-fromaltstack
    loop
    op-0 op-equalverify op-nip bytes-hex 00000000 bsv-push op-cat op-hash256
    op-rot 24 board-assert-inputs ;

: showdown-board-and-wager ( script -- script )
    ( Preimage, card commitments, actual river state -> preimage, equal matched wager, board and holes. )
    op-over showdown-commitment-prefix bsv-push op-swap op-cat op-toaltstack
    op-dup 44 8 poker-read-bytes script-le-unsigned
    op-dup op-0 10001 bsv-num op-within op-verify
    6 0 do op-over 52 i 8 * + 8 poker-read-bytes script-le-unsigned op-over op-numequalverify loop
    op-toaltstack 136 5 poker-read-bytes op-swap 0 12 poker-read-bytes op-cat
    17 0 do op-dup i rank-card 52 bsv-num op-lessthan op-verify loop
    op-fromaltstack op-swap ;

: showdown-check-distinct ( script cell -- script ) { code first }
    code 17 0 do first i < if
        op-dup first 1 poker-read-bytes op-over i 1 poker-read-bytes op-equal op-not op-verify
    then loop ;

: showdown-equal-pot ( script -- script )
    ( One equal contribution tier. Compute best rank, split size and odd chips once. )
    op-0 6 0 do 6 i - script-pick-depth op-max loop
    op-0 6 0 do 7 i - script-pick-depth op-2 op-pick op-numequal op-add loop
    8 script-pick-depth op-6 op-mul
    op-2dup op-swap op-mod op-toaltstack op-swap op-div op-fromaltstack ;

: showdown-seat-output ( script cell -- script ) { code seat }
    ( Rank, equal share and remaining odd chips, serialized payments. )
    code op-toaltstack 8 seat - script-pick-depth op-3 op-pick op-numequal op-if
        op-dup op-0notequal op-tuck op-sub op-swap op-2 op-pick op-add
    op-else op-0 op-endif
    10 script-pick-depth 260000 bsv-num op-swap op-sub op-add
    op-8 op-num2bin
    bytes-hex 19 showdown-payees seat 25 * 25 bytes-slice bytes-cat bsv-push op-cat
    op-fromaltstack op-swap op-cat ;

bsv-effect: showdown-payment-guard -- script ;
: showdown-payment-guard
    bsv-empty op-dup poker-preimage-check op-fromaltstack flop-assert-output-hash op-1 ;

bsv-effect: live-showdown-code -- script ;
: live-showdown-code
    ( Preimage, fee outpoint, proof parent prefix, packed descriptions, card commitments, river state. )
    bsv-empty op-depth op-6 op-numequalverify
    op-dup 133 2 poker-read-bytes bytes-hex 0302 bsv-push op-equalverify op-toaltstack
    op-size 396 bsv-num op-numequalverify op-toaltstack
    showdown-proof-parent op-fromaltstack op-fromaltstack showdown-board-and-wager
    17 0 do i showdown-check-distinct loop
    6 0 do i hold-em-rank-seat loop
    op-6 op-roll op-drop showdown-equal-pot op-0
    6 0 do i 1+ 6 mod showdown-seat-output loop
    op-fromaltstack op-cat op-hash256 op-toaltstack
    bsv-empty op-2drop 5 script-append-repeated
    op-codeseparator showdown-payment-guard bsv-cat-code ;

bsv-effect: showdown-river-check-code -- script ;
: showdown-river-check-code bsv-empty 3 5 showdown-wait-hash board-check-code ;

bsv-effect: showdown-enabled-river-wait -- script ;
: showdown-enabled-river-wait
    bsv-empty 2 4 river-proof-descriptions showdown-wait-hash river-betting-hash board-reveal-with-templates ;
