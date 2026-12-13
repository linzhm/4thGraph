REQUIRE stdlib/script-fragments.fth
REQUIRE ./forth/poseidon2-constants.fth

: babybear-prime ( -- cell ) 2013265921 ;
: append-babybear-reduce ( script -- script ) babybear-prime bsv-num op-mod ;
: append-babybear-multiply ( script -- script ) op-mul append-babybear-reduce ;

: poseidon-u32-at ( bytes cell -- cell ) 4 * 4 bytes-slice bytes>u64-le ;

( Runtime cells are normal, reduced ScriptNums with cell 23 on top. )
( Temporary state rows are put on altstack from cell 23 down to cell 0. )

: eager-sbox ( -- script )
    bsv-empty append-babybear-reduce
    op-dup op-dup append-babybear-multiply
    op-dup op-dup append-babybear-multiply
    append-babybear-multiply append-babybear-multiply ;

( The round sum satisfies 0 <= x <= 2p - 2. )
( The same x^7 addition chain needs at most 29 signed ScriptNum bytes. )
: append-sbox-power ( script -- script )
    op-dup op-dup op-mul
    op-dup op-dup op-mul
    op-mul op-mul ;

: deferred-sbox ( -- script )
    bsv-empty append-sbox-power append-babybear-reduce ;

: append-round-sbox ( script cell script -- script )
    { code constant sbox -- }
    code constant bsv-num op-add sbox bsv-cat-code ;

: append-full-sboxes ( script cell script -- script )
    { code round sbox -- }
    code
    24 0 do
        i script-pick-depth
        poseidon-full-constants round 24 * 23 i - + poseidon-u32-at sbox append-round-sbox
        op-toaltstack
    loop
    12 script-drop-pairs 24 script-restore-items ;

( External linear layer: M4 on six consecutive blocks, then add column sums. )
: poseidon-m4 ( -- bytes ) bytes-hex 05070103040601010103050701010406 ;

: append-m4-row ( script cell cell -- script )
    { code row compact -- }
    code compact 0= if op-0 then
    4 0 do
        compact 0= i 0> or if 24 else 23 then
        row 4 / 4 * i + - script-pick-depth
        poseidon-m4 row 4 mod 4 * i + bytes-index
        dup 1 = compact and if drop else bsv-num op-mul then
        compact 0= i 0> or if op-add then
    loop op-toaltstack ;

: append-m4 ( script cell -- script )
    { code compact -- }
    code 24 0 do 23 i - compact append-m4-row loop
    12 script-drop-pairs 24 script-restore-items ;

: append-external-column-sum ( script cell -- script )
    { code column -- }
    code op-0
    6 0 do 24 i 4 * - script-pick-depth op-add loop ;

: append-external-layer ( script script cell -- script )
    { code reduce compact -- }
    code compact append-m4
    4 0 do i append-external-column-sum loop
    24 0 do
        4 i + script-pick-depth
        4 23 i - 4 mod - script-pick-depth
        op-add reduce bsv-cat-code op-toaltstack
    loop
    14 script-drop-pairs 24 script-restore-items ;

( Internal linear layer: shared sum plus one weighted cell per row. )
: append-partial-sbox ( script cell script -- script )
    { code round sbox -- }
    code 23 bsv-num op-roll
    poseidon-partial-constants round poseidon-u32-at sbox append-round-sbox
    bsv-empty op-swap op-toaltstack 23 script-append-repeated
    23 script-restore-items ;

: append-internal-layer ( script script -- script )
    { code reduce -- }
    code op-0 24 0 do i 1 + script-pick-depth op-add loop
    24 0 do
        i 1 + script-pick-depth
        poseidon-internal-diagonal 23 i - poseidon-u32-at bsv-num op-mul
        op-over op-add reduce bsv-cat-code op-toaltstack
    loop
    op-drop 12 script-drop-pairs 24 script-restore-items ;

( Defer the external reduction only when the next round applies a full S-box. )
: append-poseidon2-rounds ( script script script script script cell cell -- script )
    { code full-sbox partial-sbox external-reduce internal-reduce defer-linear compact -- }
    code defer-linear if bsv-empty else external-reduce then compact append-external-layer
    4 0 do
        i full-sbox append-full-sboxes
        defer-linear i 3 < and if bsv-empty else external-reduce then compact append-external-layer
    loop
    21 0 do i partial-sbox append-partial-sbox internal-reduce append-internal-layer loop
    8 4 do
        i full-sbox append-full-sboxes
        defer-linear i 7 < and if bsv-empty else external-reduce then compact append-external-layer
    loop ;

: poseidon2-permutation ( script -- script )
    { sbox -- }
    bsv-empty sbox sbox bsv-empty append-babybear-reduce dup 0 0 append-poseidon2-rounds ;

: append-cached-reduce ( script cell -- script )
    script-pick-depth op-mod ;

( Runtime stack at entry and exit: 24 field cells in state order. )
( Insert p below the state and count cells above p at each reduction. )
: cached-modulus-permutation-options ( cell cell -- script )
    { defer-linear compact -- }
    bsv-empty bsv-empty op-toaltstack 24 script-append-repeated
    babybear-prime bsv-num 24 script-restore-items
    bsv-empty append-sbox-power 25 append-cached-reduce
    bsv-empty append-sbox-power 24 append-cached-reduce
    bsv-empty 29 append-cached-reduce
    bsv-empty 26 append-cached-reduce
    defer-linear compact append-poseidon2-rounds
    24 bsv-num op-roll op-drop ;

: cached-modulus-permutation ( -- script )
    0 0 cached-modulus-permutation-options ;

: deferred-permutation-options ( cell cell -- script )
    { defer-linear compact -- }
    bsv-empty deferred-sbox dup bsv-empty append-babybear-reduce dup
    defer-linear compact append-poseidon2-rounds ;

: append-from-montgomery ( script -- script )
    943718400 bsv-num append-babybear-multiply ;

: append-montgomery-u32 ( script -- script )
    268435454 bsv-num append-babybear-multiply 4 bsv-num op-num2bin ;

: append-read-field-word ( script -- script )
    4 bsv-num op-split op-swap script-le-unsigned
    op-dup babybear-prime bsv-num op-lessthan op-verify
    append-from-montgomery op-swap ;

: append-rate-words ( script -- script )
    bsv-empty append-read-field-word 16 script-append-repeated op-toaltstack ;

: append-drop-rate ( script -- script )
    bsv-empty 8 bsv-num op-roll op-drop 16 script-append-repeated ;

: append-rate-before-capacity ( script -- script )
    bsv-empty 23 bsv-num op-roll 8 script-append-repeated ;

( Runtime stack: 24 field cells -- eight packed Montgomery u32 words. )
: append-poseidon-digest ( script -- script )
    8 script-drop-pairs op-0
    8 0 do op-swap append-montgomery-u32 op-swap op-cat loop ;

( Emit the digest passed to ReadIOP::commit for the 33-word receipt seal prefix. )
( Runtime stack: raw-seal-prefix -- commitment-bytes. )
: append-transcript-commitment ( script script -- script )
    { code permutation -- }
    code op-size 132 bsv-num op-numequalverify
    append-rate-words 8 0 do op-0 loop permutation bsv-cat-code
    append-drop-rate op-fromaltstack append-rate-words
    append-rate-before-capacity permutation bsv-cat-code
    append-drop-rate op-fromaltstack script-le-unsigned
    ( Check the raw trace exponent, then convert the same word for hashing. )
    op-dup 24 bsv-num op-lessthanorequal op-verify append-from-montgomery
    15 0 do op-0 loop append-rate-before-capacity permutation bsv-cat-code
    append-poseidon-digest ;

: transcript-commitment ( -- script )
    bsv-empty eager-sbox poseidon2-permutation append-transcript-commitment ;

( Runtime stack: expected-commitment raw-seal-prefix -- true. )
: check-transcript-commitment ( -- script )
    transcript-commitment op-equal ;
