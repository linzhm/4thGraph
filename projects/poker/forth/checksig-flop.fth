REQUIRE rebet-flop.fth
REQUIRE reveal-checksig-deferred.fth

bsv-effect: flop-checksig-atom -- script ;
: flop-checksig-atom
    bsv-empty reveal-native-multiply ;

: flop-checksig-challenge ( script cell bytes bytes bytes -- script ) { code depth context key cipher }
    code op-dup 128 reveal-native-scalar depth bsv-num op-pick
    context key cipher reveal-challenge op-nip op-numequalverify ;

: flop-checksig-proof ( script cell cell bytes bytes bytes -- script ) { code seat offset context key cipher }
    ( Leave the bundle and packets untouched for subsequent proofs in this lane. )
    code op-over seat 227 * 227 reveal-part
    op-dup 0 33 reveal-part op-over 131 32 reveal-part reveal-decode op-2drop
    op-dup 33 33 reveal-part op-over 163 32 reveal-part reveal-decode op-2drop
    op-dup 66 33 reveal-part op-over 195 32 reveal-part reveal-decode op-2drop

    ( Verify A = eP + zG. )
    op-over offset 896 reveal-part key reveal-native-fixed-base
    op-dup 64 64 reveal-part
    op-2 op-pick 33 32 reveal-part op-3 op-pick 163 32 reveal-part op-cat op-equalverify
    2 context key cipher flop-checksig-challenge
    op-dup 160 reveal-native-scalar op-2 op-pick 99 reveal-native-scalar op-numequalverify
    flop-checksig-atom bsv-cat-code

    ( Verify the first term of B = zC1 + eT, preserving the result for the sum. )
    op-over offset 896 + 896 reveal-part cipher reveal-native-fixed-base
    2 reveal-native-response reveal-native-no-adjustment
    op-dup 64 64 reveal-part op-swap flop-checksig-atom bsv-cat-code

    ( Verify the second term and add both results. )
    op-2 op-pick offset 1792 + 896 reveal-part
    op-dup 0 64 reveal-part
    op-3 op-pick 0 32 reveal-part op-4 op-pick 131 32 reveal-part op-cat op-equalverify
    3 context key cipher flop-checksig-challenge reveal-native-no-adjustment
    op-dup 64 64 reveal-part op-swap flop-checksig-atom bsv-cat-code
    op-2 op-pick 66 32 reveal-part op-3 op-pick 195 32 reveal-part op-cat
    reveal-native-sum op-drop ;

: flop-checksig-seat ( script cell cell -- script ) { code seat offset }
    code seat offset
    flop-contexts shard-card 192 * seat 32 * + 32 bytes-slice
    reveal-board-keys seat 33 * 33 bytes-slice
    flop-cipher-points shard-card 161 * 33 bytes-slice
    flop-checksig-proof ;

: flop-checksig-card ( script cell -- script ) { code card }
    ( Both sibling lanes must commit to the identical bundle of six verified tokens. )
    code op-0 op-1 op-0
    6 0 do i flop-add-unverified-token loop
    op-3 op-pick 1362 1 reveal-part script-le-unsigned
    op-dup 52 bsv-num op-lessthan op-verify 64 bsv-num op-mul
    reveal-card-points bsv-push op-swap op-split op-nip 64 bsv-num op-split op-drop
    32 bsv-num op-split script-le-unsigned op-swap script-le-unsigned op-swap
    secp256k1-add-affine
    flop-cipher-points card 161 * 97 + 32 bytes-slice bsv-num-be
    flop-cipher-points card 161 * 129 + 32 bytes-slice bsv-num-be reveal-equals
    op-dup 1362 1 reveal-part op-swap op-sha256 ;

: flop-checksig-guard ( script cell -- script ) { code signatures }
    code signatures 0 do reveal-native-check-deferred loop
    op-dup reveal-native-digest reveal-native-auth-digest
    ( The clear Flop card in the committed outputs must be the opened card. )
    op-3 op-pick op-size 112 bsv-num op-sub op-split op-nip
    13 shard-card + 1 poker-read-bytes op-6 op-roll op-equalverify
    flop-commitment-prefix 13 112 16 shard-card 32 * + poker-assert-authenticated-shard-output
    op-2 op-roll op-drop shard-index 1+ flop-assert-sibling-inputs op-1 ;

bsv-effect: flop-checksig-shard-guard -- script ;
: flop-checksig-shard-guard bsv-empty 90 flop-checksig-guard ;

: flop-checksig-lane-input ( script cell -- script ) { code packet-size }
    ( Preimage, fee outpoint, serialized outputs, existing bundle, auxiliary packets. )
    code op-depth op-5 op-numequalverify
    op-size packet-size bsv-num op-numequalverify op-over op-size 1363 bsv-num op-numequalverify op-drop
    op-4 op-pick reveal-native-nonzero-digest secp256k1-field op-swap
    5 0 do op-6 op-roll loop ;

: flop-checksig-lane-tail ( script script -- script ) { code guard }
    code op-drop shard-card flop-checksig-card
    op-6 op-roll op-drop op-5 op-roll op-drop
    3 0 do op-4 op-roll loop
    op-swap op-rot op-0 op-rot op-rot
    op-codeseparator guard bsv-cat-code ;

bsv-effect: flop-checksig-shard-lock -- script ;
: flop-checksig-shard-lock
    bsv-empty 8064 flop-checksig-lane-input
    3 0 do
        shard-index 2 mod 3 * i + i 2688 * flop-checksig-seat
    loop
    flop-checksig-shard-guard flop-checksig-lane-tail ;

: flop-expand-checksig-description ( script -- script )
    ( Commit once to the multiply program and to all literal output fragments. )
    op-dup op-sha256 flop-output-description-hash bsv-push op-equalverify
    op-4 op-split op-swap script-le-unsigned op-split op-swap op-toaltstack
    op-0 op-swap
    bsv-empty flop-append-template-run 54 script-append-repeated
    flop-append-literal op-0 op-equalverify op-fromaltstack op-drop ;

bsv-effect: preflop-checksig-rebet-lock -- script ;
: preflop-checksig-rebet-lock
    bsv-empty preflop-state bsv-push op-codeseparator
    bsv-empty flop-expand-checksig-description preflop-rebet-with-description ;
