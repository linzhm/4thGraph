REQUIRE BSV
REQUIRE stdlib/secp256k1.fth
REQUIRE reveal-loop-profile.fth
REQUIRE reveal-paired-windows.fth

bytes-param: reveal-context 32 ;
bytes-param: reveal-key 33 ;
bytes-param: reveal-key-x 32 ;
bytes-param: reveal-key-y 32 ;
bytes-param: reveal-c1 33 ;
bytes-param: reveal-c1-x 32 ;
bytes-param: reveal-c1-y 32 ;
bytes-param: reveal-c2-x 32 ;
bytes-param: reveal-c2-y 32 ;
bytes-param: reveal-board-contexts 192 ;
bytes-param: reveal-board-keys 198 ;
bytes-param: reveal-board-keys-xy 384 ;
bytes-param: reveal-card-points 3328 ;

\ Dynamic witness: 33-byte token, 98-byte proof, three 32-byte LE y coordinates.
\ Public parameters are from #404's verified transcript for one card slot.
: reveal-part ( script cell cell -- script ) { code start width }
    code start bsv-num op-split op-nip width bsv-num op-split op-drop ;

: reveal-decode ( script -- script )
    ( Compressed Arkworks point, y bytes -> canonical finite x, y. )
    script-le-unsigned op-dup secp256k1-field op-lessthan op-verify
    op-swap 32 bsv-num op-split op-toaltstack script-le-unsigned op-swap
    op-over secp256k1-field op-lessthan op-verify
    op-over op-dup op-mul op-2 op-pick op-mul op-7 op-add secp256k1-reduce
    op-over op-dup op-mul secp256k1-reduce op-numequalverify
    op-dup secp256k1-field op-2 op-div op-greaterthan 128 bsv-num op-mul
    op-fromaltstack script-le-unsigned op-numequalverify ;

: reveal-xmd ( script -- script )
    ( Arkworks 0.5 DefaultFieldHasher over this scalar field uses 48-byte Z_pad and output. )
    op-0 48 bsv-num op-num2bin op-swap op-cat
    bytes-hex 0030007a6966666c652f444c45512f76310e bsv-push op-cat op-sha256
    op-dup bytes-hex 017a6966666c652f444c45512f76310e bsv-push op-cat op-sha256
    op-swap op-over op-xor bytes-hex 027a6966666c652f444c45512f76310e bsv-push op-cat op-sha256
    op-16 op-split op-drop op-cat
    bsv-empty op-1 op-split 47 script-append-repeated
    bsv-empty op-swap op-cat 47 script-append-repeated
    script-le-unsigned secp256k1-order op-mod ;

: reveal-challenge ( script bytes bytes bytes -- script ) { code context key c1 }
    code context bsv-push op-sha256
    bytes-hex 0000000000000002706b0000000000000021 bsv-push op-cat
    key bsv-push op-cat op-sha256
    bytes-hex 000000000000000573686172650000000000000021 bsv-push op-cat
    op-over 0 33 reveal-part op-cat op-sha256
    bytes-hex 000000000000000263310000000000000021 bsv-push op-cat
    c1 bsv-push op-cat op-sha256
    bytes-hex 0000000000000003745f670000000000000021 bsv-push op-cat
    op-over 33 33 reveal-part op-cat op-sha256
    bytes-hex 0000000000000004745f63310000000000000021 bsv-push op-cat
    op-over 66 33 reveal-part op-cat op-sha256 reveal-xmd ;

: reveal-joint-bit ( script -- script )
    ( ax ay bx by s t mask X Y Z -> same operands, next mask, doubled sum. )
    secp256k1-double
    5 script-pick-depth op-4 op-pick op-div op-2 op-mod op-if
        op-9 op-pick op-9 op-pick secp256k1-add-affine
    op-endif
    op-4 op-pick op-4 op-pick op-div op-2 op-mod op-if
        op-7 op-pick op-7 op-pick secp256k1-add-affine
    op-endif
    op-3 op-roll op-2 op-div op-3 op-roll op-3 op-roll op-3 op-roll ;

: reveal-joint-table ( script -- script )
    ( ax ay bx by s t -> ax ay bx by s t and the complete projective point A+B. )
    op-5 op-pick op-5 op-pick op-1
    op-6 op-pick op-6 op-pick secp256k1-add-affine ;

: reveal-joint-pick ( script -- script )
    ( Select an affine base or the complete sum in projective coordinates. )
    op-dup op-2 op-lessthan op-if
        op-drop 10 script-pick-depth 10 script-pick-depth op-1
    op-else
        op-2 op-numequal op-if
            12 script-pick-depth 12 script-pick-depth op-1
        op-else
            6 script-pick-depth 6 script-pick-depth 6 script-pick-depth
        op-endif
    op-endif ;

: reveal-joint-table-bit ( script -- script )
    ( ax ay bx by s t qx qy qz mask X Y Z -> same table, next mask, next sum. )
    secp256k1-double
    op-8 op-pick op-4 op-pick op-div op-2 op-mod
    op-8 op-pick op-5 op-pick op-div op-2 op-mod
    op-swap op-2 op-mul op-add op-dup op-if
        reveal-joint-pick secp256k1-add
    op-else
        op-drop
    op-endif
    op-3 op-roll op-2 op-div op-3 op-roll op-3 op-roll op-3 op-roll ;

: reveal-joint-baseline ( script -- script )
    bytes-hex 8000000000000000000000000000000000000000000000000000000000000000 bsv-num-be
    op-0 op-1 op-0 bsv-empty reveal-joint-bit 256 script-append-repeated
    bsv-empty op-toaltstack 3 script-append-repeated
    bsv-empty op-drop 7 script-append-repeated 3 script-restore-items ;

: reveal-joint-compact ( script -- script )
    reveal-joint-table
    bytes-hex 8000000000000000000000000000000000000000000000000000000000000000 bsv-num-be
    op-0 op-1 op-0 bsv-empty reveal-joint-table-bit bsv-compact-stack 256 script-append-repeated
    bsv-empty op-toaltstack 3 script-append-repeated
    bsv-empty op-2drop 5 script-append-repeated 3 script-restore-items ;

: reveal-optimized-round ( script -- script )
    poker-proof-doublings 7 = if reveal-paired-step else
        reveal-indexed-loop? if reveal-indexed-bit else reveal-joint-table-bit then
    then bsv-compact-stack ;

: reveal-joint ( script -- script )
    poker-proof-doublings 7 = if
        reveal-joint-paired
    else
        bsv-optimize? if
            reveal-indexed-loop? if reveal-joint-indexed else reveal-joint-compact then
        else
            reveal-joint-baseline
        then
    then ;

: reveal-equals ( script -- script )
    ( X Y Z x y -> consume both points and prove equality. )
    op-2 op-pick op-0notequal op-verify
    op-2 op-pick op-mul op-3 op-pick op-sub secp256k1-reduce op-0 op-numequalverify
    op-over op-mul op-3 op-pick op-sub secp256k1-reduce op-0 op-numequalverify
    op-2drop op-drop ;

: reveal-proof-result ( script -- script )
    ( p blob e z ax ay bx by -> p blob e z X Y Z )
    op-4 op-pick 6 script-pick-depth reveal-joint ;

: reveal-check ( script bytes bytes bytes bytes bytes bytes bytes -- script ) { code context key key-x key-y c1 c1-x c1-y }
    ( Preserve the outer stack and blob. Field prime must be at the bottom. )
    code op-size 227 bsv-num op-numequalverify
    context key c1 reveal-challenge op-over 99 32 reveal-part script-le-unsigned
    op-dup secp256k1-order op-lessthan op-verify

    secp256k1-gx secp256k1-gy key-x bsv-num-be key-y bsv-num-be
    reveal-proof-result
    5 script-pick-depth 33 33 reveal-part 6 script-pick-depth 163 32 reveal-part reveal-decode
    reveal-equals

    c1-x bsv-num-be c1-y bsv-num-be
    op-4 op-pick 0 33 reveal-part 5 script-pick-depth 131 32 reveal-part reveal-decode
    reveal-proof-result
    5 script-pick-depth 66 33 reveal-part 6 script-pick-depth 195 32 reveal-part reveal-decode
    reveal-equals op-2drop ;

bsv-effect: reveal-lock -- script ;
: reveal-lock
    bsv-empty op-depth op-1 op-numequalverify secp256k1-field op-swap
    reveal-context reveal-key reveal-key-x reveal-key-y
    reveal-c1 reveal-c1-x reveal-c1-y reveal-check op-2drop op-1 ;

: reveal-add-share ( script cell bytes bytes bytes bytes -- script ) { code seat contexts c1 c1-x c1-y }
    code op-3 op-pick seat 227 * 227 reveal-part
    contexts seat 32 * 32 bytes-slice
    reveal-board-keys seat 33 * 33 bytes-slice
    reveal-board-keys-xy seat 64 * 32 bytes-slice
    reveal-board-keys-xy seat 64 * 32 + 32 bytes-slice c1 c1-x c1-y reveal-check
    op-dup 0 33 reveal-part op-swap 131 32 reveal-part reveal-decode secp256k1-add-affine ;

: reveal-card-equations ( script bytes bytes bytes bytes bytes bytes -- script ) { code contexts c1 c1-x c1-y c2-x c2-y }
    ( Input: one proof bundle. Output: field and the original verified proof bundle. )
    code op-depth op-1 op-numequalverify op-size 1363 bsv-num op-numequalverify
    secp256k1-field op-swap op-0 op-1 op-0
    6 0 do i contexts c1 c1-x c1-y reveal-add-share loop

    ( Six verified tokens plus the claimed canonical card must add to c2. )
    op-3 op-pick 1362 1 reveal-part script-le-unsigned
    op-dup 52 bsv-num op-lessthan op-verify 64 bsv-num op-mul
    reveal-card-points bsv-push op-swap op-split op-nip 64 bsv-num op-split op-drop
    32 bsv-num op-split script-le-unsigned op-swap script-le-unsigned op-swap
    secp256k1-add-affine
    c2-x bsv-num-be c2-y bsv-num-be reveal-equals ;

bsv-effect: reveal-card-lock -- script ;
: reveal-card-lock
    bsv-empty reveal-board-contexts reveal-c1 reveal-c1-x reveal-c1-y
    reveal-c2-x reveal-c2-y reveal-card-equations op-2drop op-1 ;
