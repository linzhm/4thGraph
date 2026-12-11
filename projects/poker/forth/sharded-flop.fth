REQUIRE funded-flop.fth

bytes-param: flop-shard-width 1 ;
bytes-param: flop-shard-index 1 ;

: shard-width ( -- cell ) flop-shard-width byte>cell ;
: shard-index ( -- cell ) flop-shard-index byte>cell ;
: shard-count ( -- cell ) 18 shard-width / ;
: shard-card ( -- cell ) shard-index 6 shard-width / / ;

: flop-read-ancestor ( script -- script )
    ( remaining-encoded-ancestors prior-hash -> remaining next-hash. )
    op-toaltstack op-4 op-split op-swap script-le-unsigned op-split op-swap
    op-dup 0 5 poker-read-bytes bytes-hex 0200000002 bsv-push op-equalverify
    op-dup 5 36 poker-read-bytes op-fromaltstack bytes-hex 00000000 bsv-push op-cat
    op-equalverify op-hash256 ;

: flop-last-outpoint ( script -- script )
    ( activation hash followed by six length-prefixed preflop transactions -> last Call outpoint. )
    32 bsv-num op-split op-swap
    bsv-empty flop-read-ancestor 6 script-append-repeated
    op-swap op-0 op-equalverify bytes-hex 00000000 bsv-push op-cat ;

: poker-ordered-inputs ( script cell cell -- script ) { code count first }
    ( Game outpoint, fee outpoint, Activate hash -> hashPrevouts. )
    code op-toaltstack op-cat
    count 0 do
        op-fromaltstack op-dup op-toaltstack
        i first + 4 cell>le-bytes bsv-push op-cat op-cat
    loop
    op-fromaltstack op-drop op-hash256 ;

: flop-ordered-inputs ( script cell -- script ) 1 poker-ordered-inputs ;

: flop-assert-input-set ( script cell -- script ) { code lane }
    ( Ancestry, fee outpoint, authenticated preimage -> nothing. )
    code op-over op-size 36 bsv-num op-numequalverify op-drop
    op-2 op-pick 0 32 poker-read-bytes op-3 op-pick flop-last-outpoint
    lane 0= if
        op-dup
    else
        op-over lane 4 cell>le-bytes bsv-push op-cat
    then
    op-3 op-pick 68 36 poker-read-bytes op-equalverify
    op-3 op-pick op-2 op-pick shard-count flop-ordered-inputs
    op-2 op-pick 4 32 poker-read-bytes op-equalverify op-2drop op-2drop ;

: flop-commitment-prefix ( -- bytes ) bytes-hex 000000000000000067006a4c63 ;

: poker-assert-authenticated-shard-output ( script bytes cell cell cell -- script ) { code prefix prefix-size size offset }
    ( Bundle digest, serialized outputs, ancestry, fee outpoint, authenticated preimage -> ancestry, fee, preimage. )
    code op-3 op-pick op-size size bsv-num op-sub op-split op-nip
    op-dup 0 prefix-size poker-read-bytes prefix bsv-push op-equalverify
    offset 32 poker-read-bytes 5 script-pick-depth op-equalverify
    op-3 op-pick op-hash256
    op-over op-size 52 bsv-num op-sub op-split op-nip pels-assert-all
    12 32 poker-read-bytes op-equalverify
    op-4 op-roll op-drop op-3 op-roll op-drop ;

: poker-assert-shard-output ( script bytes cell cell cell -- script ) { code prefix prefix-size size offset }
    code op-dup poker-preimage-check
    prefix prefix-size size offset poker-assert-authenticated-shard-output ;

: flop-assert-shard-output ( script -- script )
    flop-commitment-prefix 13 112 16 shard-card 32 * + poker-assert-shard-output ;

bsv-effect: flop-shard-guard -- script ;
: flop-shard-guard
    bsv-empty flop-assert-shard-output shard-index 1+ flop-assert-input-set op-1 ;

: flop-add-unverified-token ( script cell -- script ) { code seat }
    ( Only the companion shard can authorize this token. Both commit to the same bundle. )
    code op-3 op-pick seat 227 * 227 reveal-part
    op-dup 0 33 reveal-part op-swap 131 32 reveal-part reveal-decode secp256k1-add-affine ;

: flop-shard-card-window ( script cell cell cell -- script ) { code card start width }
    code op-depth op-1 op-numequalverify op-size poker-table-seats 227 * 1+ bsv-num op-numequalverify
    secp256k1-field op-swap op-0 op-1 op-0
    6 0 do i poker-table-seats < if
        i start >= i start width + < and if
            i flop-contexts card 192 * 192 bytes-slice
            flop-cipher-points card 161 * 33 bytes-slice
            flop-cipher-points card 161 * 33 + 32 bytes-slice
            flop-cipher-points card 161 * 65 + 32 bytes-slice reveal-add-share
        else
            i flop-add-unverified-token
        then
    then loop
    op-3 op-pick poker-table-seats 227 * 1 reveal-part script-le-unsigned
    op-dup 52 bsv-num op-lessthan op-verify 64 bsv-num op-mul
    reveal-card-points bsv-push op-swap op-split op-nip 64 bsv-num op-split op-drop
    32 bsv-num op-split script-le-unsigned op-swap script-le-unsigned op-swap
    secp256k1-add-affine
    flop-cipher-points card 161 * 97 + 32 bytes-slice bsv-num-be
    flop-cipher-points card 161 * 129 + 32 bytes-slice bsv-num-be reveal-equals
    op-nip op-sha256 ;

: flop-shard-card ( script cell cell -- script ) shard-width flop-shard-card-window ;

: flop-verify-lane-share ( script cell cell -- script ) { code card seat }
    ( Keep the field and original bundle for the next share. )
    code op-dup seat 227 * 227 reveal-part
    flop-contexts card 192 * seat 32 * + 32 bytes-slice
    reveal-board-keys seat 33 * 33 bytes-slice
    reveal-board-keys-xy seat 64 * 32 bytes-slice
    reveal-board-keys-xy seat 64 * 32 + 32 bytes-slice
    flop-cipher-points card 161 * 33 bytes-slice
    flop-cipher-points card 161 * 33 + 32 bytes-slice
    flop-cipher-points card 161 * 65 + 32 bytes-slice
    reveal-check op-drop ;

: poker-lane-width ( -- cell ) poker-table-seats 1+ 2 / ;
: poker-lane-card ( script cell cell -- script ) { code card lane }
    poker-share-only-lane? lane 1 = and if
        ( Both lanes are mandatory inputs and bind the same bundle digest in the authenticated outputs. )
        code op-depth op-1 op-numequalverify op-size poker-table-seats 227 * 1+ bsv-num op-numequalverify
        secp256k1-field op-swap
        poker-table-seats poker-lane-width do card i flop-verify-lane-share loop
        op-nip op-sha256
    else
        code card lane poker-lane-width * poker-lane-width flop-shard-card-window
    then ;
: poker-lane-runs ( cell -- cell )
    if poker-table-seats poker-lane-width - else poker-lane-width then 2 * ;

bsv-effect: flop-shard-lock -- script ;
: flop-shard-lock
    ( preimage fee-outpoint ancestry serialized-outputs bundle )
    bsv-empty op-depth op-5 op-numequalverify
    op-4 op-roll op-toaltstack op-3 op-roll op-toaltstack op-2 op-roll op-toaltstack op-swap op-toaltstack
    shard-card shard-index 6 shard-width / mod shard-width * flop-shard-card
    op-fromaltstack op-fromaltstack op-fromaltstack op-fromaltstack
    op-codeseparator flop-shard-guard bsv-cat-code ;

: flop-assert-sharded-successor-with-template ( script cell bytes -- script ) { code relative template }
    ( Authenticated preimage, state, cards, three bundle digests. )
    code op-over op-swap op-cat flop-commitment-prefix bsv-push op-swap op-cat op-toaltstack
    op-swap relative template flop-successor-with-template flop-serialize-output op-fromaltstack op-cat op-hash256
    flop-assert-output-hash op-1 ;

: flop-assert-sharded-successor-code ( script cell -- script ) { code relative }
    code relative relative if flop-relative-betting-template else flop-betting-template then
    script>bytes flop-assert-sharded-successor-with-template ;

: flop-assert-sharded-successor ( script -- script ) 0 flop-assert-sharded-successor-code ;

: flop-sharded-main ( script -- script )
    ( preimage fee-outpoint ancestry cards three-bundle-hashes signature state )
    op-depth op-7 op-numequalverify
    op-2 op-roll op-size 96 bsv-num op-numequalverify op-toaltstack
    op-2 op-roll op-size op-3 op-numequalverify op-dup flop-distinct op-toaltstack
    op-swap preflop-authorize op-toaltstack
    op-swap op-rot op-dup poker-preimage-check op-dup op-toaltstack
    0 flop-assert-input-set
    op-fromaltstack op-fromaltstack op-fromaltstack op-fromaltstack
    flop-assert-sharded-successor ;

bsv-effect: sharded-preflop-lock -- script ;
: sharded-preflop-lock
    bsv-empty preflop-state bsv-push
    op-dup 33 1 poker-read-bytes script-le-unsigned op-2 op-numequal op-if
        flop-sharded-main
    op-else
        op-depth op-5 op-numequalverify
        op-swap preflop-authorize
        op-3 op-pick poker-preimage-check poker-check-game-and-fee
        preflop-next-state preflop-assert-successor op-1
    op-endif ;
