REQUIRE stdlib/script-fragments.fth
REQUIRE ./forth/poseidon2-constants.fth

: babybear-prime ( -- cell ) 2013265921 ;
: append-babybear-reduce ( script -- script ) babybear-prime bsv-num op-mod ;
: append-babybear-multiply ( script -- script ) op-mul append-babybear-reduce ;

: poseidon-u32-at ( bytes cell -- cell ) 4 * 4 bytes-slice bytes>u64-le ;

( Runtime cells are normal, reduced ScriptNums with cell 23 on top. )
( Temporary state rows are put on altstack from cell 23 down to cell 0. )

: append-sbox ( script -- script )
    op-dup op-dup append-babybear-multiply
    op-dup op-dup append-babybear-multiply
    append-babybear-multiply append-babybear-multiply ;

: append-round-sbox ( script cell -- script )
    bsv-num op-add append-babybear-reduce append-sbox ;

: append-full-sboxes ( script cell -- script )
    { code round -- }
    code
    24 0 do
        i script-pick-depth
        poseidon-full-constants round 24 * 23 i - + poseidon-u32-at append-round-sbox
        op-toaltstack
    loop
    12 script-drop-pairs 24 script-restore-items ;

( External linear layer: M4 on six consecutive blocks, then add column sums. )
: poseidon-m4 ( -- bytes ) bytes-hex 05070103040601010103050701010406 ;

: append-m4-row ( script cell -- script )
    { code row -- }
    code op-0
    4 0 do
        24 row 4 / 4 * i + - script-pick-depth
        poseidon-m4 row 4 mod 4 * i + bytes-index bsv-num op-mul op-add
    loop op-toaltstack ;

: append-m4 ( script -- script )
    24 0 do 23 i - append-m4-row loop
    12 script-drop-pairs 24 script-restore-items ;

: append-external-column-sum ( script cell -- script )
    { code column -- }
    code op-0
    6 0 do 24 i 4 * - script-pick-depth op-add loop ;

: append-external-layer ( script -- script )
    append-m4
    4 0 do i append-external-column-sum loop
    24 0 do
        4 i + script-pick-depth
        4 23 i - 4 mod - script-pick-depth
        op-add append-babybear-reduce op-toaltstack
    loop
    14 script-drop-pairs 24 script-restore-items ;

( Internal linear layer: shared sum plus one weighted cell per row. )
: append-partial-sbox ( script cell -- script )
    { code round -- }
    code 23 bsv-num op-roll
    poseidon-partial-constants round poseidon-u32-at append-round-sbox
    bsv-empty op-swap op-toaltstack 23 script-append-repeated
    23 script-restore-items ;

: append-internal-layer ( script -- script )
    op-0 24 0 do i 1 + script-pick-depth op-add loop
    24 0 do
        i 1 + script-pick-depth
        poseidon-internal-diagonal 23 i - poseidon-u32-at bsv-num op-mul
        op-over op-add append-babybear-reduce op-toaltstack
    loop
    op-drop 12 script-drop-pairs 24 script-restore-items ;

: append-poseidon2-permutation ( script -- script )
    append-external-layer
    4 0 do i append-full-sboxes append-external-layer loop
    21 0 do i append-partial-sbox append-internal-layer loop
    8 4 do i append-full-sboxes append-external-layer loop ;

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
: transcript-commitment ( -- script )
    bsv-empty op-size 132 bsv-num op-numequalverify
    append-rate-words 8 0 do op-0 loop append-poseidon2-permutation
    append-drop-rate op-fromaltstack append-rate-words
    append-rate-before-capacity append-poseidon2-permutation
    append-drop-rate op-fromaltstack script-le-unsigned
    ( Check the raw trace exponent, then convert the same word for hashing. )
    op-dup 24 bsv-num op-lessthanorequal op-verify append-from-montgomery
    15 0 do op-0 loop append-rate-before-capacity append-poseidon2-permutation
    append-poseidon-digest ;

( Runtime stack: expected-commitment raw-seal-prefix -- true. )
: check-transcript-commitment ( -- script )
    transcript-commitment op-equal ;
