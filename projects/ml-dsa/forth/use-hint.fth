REQUIRE stdlib/script-fragments.fth

( FIPS 204 UseHint and w1Encode for a vector of three-byte residues.
  The Script consumes the residues and sorted two-byte sparse indices. )

: hint-check-residue-width ( script cell -- script )
    768 * swap op-over op-size swap bsv-num op-numequalverify op-drop ;

: hint-scale-indices ( script -- script )
    ( Global indices fit 11 bits. Validate every two-byte lane, then
      multiply the packed vector by three without carrying across lanes.
      Keep its byte length so a partial index still fails its split. )
    op-size bytes-hex 00f8 128 script-push-tiled
    op-over op-split op-drop op-2 op-pick op-and op-bin2num op-not op-verify
    op-swap op-bin2num op-3 op-mul op-swap op-num2bin ;

: hint-keep-patch-constants ( script cell -- script )
    ( Keep twice gamma2, the exclusive positive cutoff, the equivalent
      downward step and q-1 below the residues and sparse indices. )
    swap op-toaltstack op-toaltstack
    over 2 * bsv-num over 1+ bsv-num
    over 2 * 8380416 swap - bsv-num 8380416 bsv-num
    op-fromaltstack op-fromaltstack swap drop ;

: hint-adjust-one ( script -- script )
    ( Runtime: patch one occupied index. At q-1 the remainder is zero
      and the special negative low digit selects the downward step. )
    op-size op-0notequal op-if op-2 op-split op-swap op-bin2num
    op-rot op-swap op-split op-3 op-split op-swap op-bin2num op-dup
    op-8 op-pick op-mod op-1 op-8 op-pick op-within op-if
        op-7 op-pick
    op-else
        op-5 op-pick
    op-endif op-add op-4 op-pick op-mod op-3 op-num2bin
    op-swap op-cat op-cat op-swap op-endif ;

: hint-adjust-residues ( script cell cell -- script cell )
    ( Build stack: script, row count, maximum hint count. )
    rot rot tuck hint-check-residue-width
    over 4 = if 95232 else 261888 then
    swap hint-scale-indices swap hint-keep-patch-constants bsv-empty hint-adjust-one
    2swap rot rot bsv-repeat-code rot swap bsv-cat-code
    op-size op-0 op-numequalverify op-drop
    op-toaltstack op-2drop op-2drop op-fromaltstack swap ;

: hint-patched-residues ( script cell cell -- script )
    hint-adjust-residues drop ;

: hint-repeat-coefficient ( script cell cell -- script ) { prefix value count -- }
    prefix value 3 cell>le-bytes count script-push-tiled ;

: hint-fit-six-bit-rows ( script -- script )
    3072 bsv-num op-num2bin ;

: hint-drop-rounding-constants ( script -- script )
    op-toaltstack op-2drop op-2drop op-drop op-fromaltstack ;

: hint-round-six-bit-rows ( script -- script )
    ( Keep the bias, scaling mask, digit mask, wrap bias and wrap mask
      below the residue vector. There are four rows of 256 coefficients. )
    op-toaltstack
    95231 1024 hint-repeat-coefficient op-bin2num
    8191 1024 hint-repeat-coefficient
    63 1024 hint-repeat-coefficient
    20 1024 hint-repeat-coefficient op-bin2num
    64 1024 hint-repeat-coefficient op-fromaltstack

    ( Divide by 2048 and clear neighboring bits, then divide by 93 using
      the exact reciprocal 2819 / 2^18 for the reachable input range. )
    op-bin2num op-5 op-pick op-add
    2048 bsv-num op-div hint-fit-six-bit-rows op-4 op-pick op-and op-bin2num
    2819 bsv-num op-mul 262144 bsv-num op-div
    hint-fit-six-bit-rows op-3 op-pick op-and

    ( Adding 20 sets the wrap bit only for the unadjusted digit 44. )
    op-dup op-bin2num op-3 op-pick op-add hint-fit-six-bit-rows
    op-2 op-pick op-and op-bin2num 64 bsv-num op-div
    44 bsv-num op-mul op-swap op-bin2num op-swap op-sub hint-fit-six-bit-rows
    hint-drop-rounding-constants ;

: hint-repeat-four-bit-constant ( cell cell script cell -- cell cell script )
    ( Keep the byte width and coefficient count on the build stack. )
    2over nip hint-repeat-coefficient ;

: hint-round-four-bit-rows ( script cell -- script )
    dup 768 * swap 256 * rot op-toaltstack
    261887 hint-repeat-four-bit-constant op-bin2num
    32767 hint-repeat-four-bit-constant
    31 hint-repeat-four-bit-constant
    1 hint-repeat-four-bit-constant op-bin2num
    15 hint-repeat-four-bit-constant op-fromaltstack
    swap drop

    ( After division by 512, divide each lane by 1023 using two
      divisions by 1024 and an additive correction. )
    op-bin2num op-5 op-pick op-add
    512 bsv-num op-div over bsv-num op-num2bin op-4 op-pick op-and op-bin2num
    op-dup 1024 bsv-num op-div over bsv-num op-num2bin
    op-4 op-pick op-and op-bin2num op-add op-2 op-pick op-add
    1024 bsv-num op-div swap bsv-num op-num2bin op-over op-and
    hint-drop-rounding-constants ;

( Merge the upper packed half of each digit block into the lower half.
  Reconstruct the mask from a zero half, the occupied bytes, and padding. )
: hint-zero-bytes ( script cell -- script )
    swap op-0 swap bsv-num op-num2bin ;

: hint-mask-with-padding ( script cell cell -- script ) { prefix width occupied -- }
    prefix width hint-zero-bytes
    bytes-hex ff occupied script-push-tiled op-cat
    width occupied - hint-zero-bytes op-cat ;

: hint-select-high-halves ( script cell -- script )
    bsv-tile-top op-and op-tuck op-xor op-swap ;

: hint-move-bytes ( script cell -- script )
    8 * bsv-num op-lshift op-xor ;

: hint-move-bits ( script cell cell cell -- script )
    ( Build stack: whole-byte shift, remaining bit divisor, vector width. )
    2swap bsv-num op-split op-nip op-bin2num
    rot bsv-num op-div swap bsv-num op-num2bin op-xor ;

: hint-pack-six-bit-rows ( cell script -- cell script )
    ( Each level doubles the number of packed digits in a block. )
    op-dup bytes-hex 0000003f0000 bsv-push
    over 128 * hint-select-high-halves 2 4 3072 hint-move-bits
    op-dup bytes-hex 000000000000ff0f00000000 bsv-push
    over 64 * hint-select-high-halves 4 16 3072 hint-move-bits
    op-dup 12 3 hint-mask-with-padding
    over 32 * hint-select-high-halves 9 hint-move-bytes
    op-dup 24 6 hint-mask-with-padding
    over 16 * hint-select-high-halves 18 hint-move-bytes
    op-dup 48 12 hint-mask-with-padding
    over 8 * hint-select-high-halves 36 hint-move-bytes
    op-dup 96 24 hint-mask-with-padding
    over 4 * hint-select-high-halves 72 hint-move-bytes
    op-dup 192 48 hint-mask-with-padding
    over 2 * hint-select-high-halves 144 hint-move-bytes
    op-dup 384 96 hint-mask-with-padding
    over hint-select-high-halves 288 hint-move-bytes ;

: hint-pack-four-bit-rows ( cell script -- cell script )
    ( Move each upper nibble three bytes earlier and into the high bits. )
    op-dup bytes-hex 0000000f0000 bsv-push
    over 128 * hint-select-high-halves 28 bsv-num op-lshift op-xor
    op-dup 6 1 hint-mask-with-padding
    over 64 * hint-select-high-halves 5 hint-move-bytes
    op-dup 12 2 hint-mask-with-padding
    over 32 * hint-select-high-halves 10 hint-move-bytes
    op-dup 24 4 hint-mask-with-padding
    over 16 * hint-select-high-halves 20 hint-move-bytes
    op-dup 48 8 hint-mask-with-padding
    over 8 * hint-select-high-halves 40 hint-move-bytes
    op-dup 96 16 hint-mask-with-padding
    over 4 * hint-select-high-halves 80 hint-move-bytes
    op-dup 192 32 hint-mask-with-padding
    over 2 * hint-select-high-halves 160 hint-move-bytes
    op-dup 384 64 hint-mask-with-padding
    over hint-select-high-halves 320 hint-move-bytes ;

: hint-crop-row ( script cell -- script )
    bsv-num op-split op-drop ;

: hint-crop-row-prefix ( script cell -- script )
    swap 768 bsv-num op-split op-swap swap hint-crop-row op-toaltstack ;

: hint-join-packed-rows ( script cell cell -- script )
    ( Crop each row to its encoded size, then restore their original order. )
    2dup bsv-empty swap hint-crop-row-prefix swap 1- bsv-repeat-code
    rot rot 2swap bsv-cat-code swap hint-crop-row
    bsv-empty op-fromaltstack op-swap op-cat rot 1- bsv-repeat-code bsv-cat-code ;

: hint-encode-high-digits ( script cell -- script )
    dup 4 = if
        swap hint-pack-six-bit-rows swap 192 hint-join-packed-rows
    else
        swap hint-pack-four-bit-rows swap 128 hint-join-packed-rows
    then ;

: ml-dsa-apply-hints ( script cell cell -- script )
    ( Build arguments: row count, maximum hint count. )
    hint-adjust-residues dup 4 = if
        drop hint-round-six-bit-rows 4
    else
        dup rot swap hint-round-four-bit-rows swap
    then
    hint-encode-high-digits ;
