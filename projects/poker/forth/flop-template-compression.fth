REQUIRE poker-spend.fth
REQUIRE reveal-proof.fth

bytes-param: flop-output-description-hash 32 ;
bytes-param: flop-prepared-state-hash 32 ;
bytes-param: flop-prepare-amount-sequence 12 ;

bsv-effect: flop-repeated-atom -- script ;
: flop-repeated-atom bsv-empty reveal-joint-bit ;

: flop-append-literal ( script -- script )
    ( Accumulator and description -> accumulator with one literal and unread description. )
    op-4 op-split op-swap script-le-unsigned op-split
    op-toaltstack op-cat op-fromaltstack ;

: flop-append-template-run ( script -- script )
    flop-append-literal op-fromaltstack op-dup op-toaltstack
    op-rot op-swap op-cat op-swap ;

: flop-expand-output-description ( script -- script )
    ( Description -> exact output serialization with room for the game state. )
    op-dup op-sha256 flop-output-description-hash bsv-push op-equalverify
    op-0 op-swap
    flop-repeated-atom script>bytes bsv-push
    bsv-empty op-dup op-cat 8 script-append-repeated op-toaltstack
    bsv-empty flop-append-template-run 36 script-append-repeated
    flop-append-literal op-0 op-equalverify op-fromaltstack op-drop ;

: flop-write-prepared-state ( script -- script )
    ( The first output is the current 5,290-byte game lock. Replace its 100-byte state. )
    13 bsv-num op-split 100 bsv-num op-split op-nip
    op-toaltstack op-swap op-cat op-fromaltstack op-cat ;

bsv-effect: flop-template-output-guard -- script ;
: flop-template-output-guard
    ( The expected hashOutputs is computed before CODESEPARATOR. )
    bsv-empty op-over poker-preimage-check op-0 op-0 poker-check-game-and-fee op-2drop
    op-size 52 bsv-num op-sub op-split op-nip pels-assert-all
    op-dup 44 4 poker-read-bytes bytes-hex 00000000 bsv-push op-equalverify
    op-dup 0 12 poker-read-bytes flop-prepare-amount-sequence bsv-push op-equalverify
    pels-save-output-hash op-drop op-fromaltstack op-fromaltstack op-equalverify op-1 ;

bsv-effect: flop-template-preparer -- script ;
: flop-template-preparer
    ( preimage fee-outpoint verified-state output-description )
    bsv-empty op-depth op-4 op-numequalverify
    op-over op-size 100 bsv-num op-numequalverify op-sha256
    flop-prepared-state-hash bsv-push op-equalverify
    flop-expand-output-description flop-write-prepared-state op-hash256 op-toaltstack
    op-codeseparator flop-template-output-guard bsv-cat-code ;
