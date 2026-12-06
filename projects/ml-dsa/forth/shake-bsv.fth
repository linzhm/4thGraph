REQUIRE BSV

( SHAKE256 with a 136-byte rate and a 200-byte Keccak state.
  Bytes crossing the sponge boundary are little-endian within each lane.
  The internal Script state uses big-endian lanes for vector shifts. )

: shake-zero-bytes ( script cell -- script )
    swap op-0 swap bsv-num op-num2bin ;

: shake-rotate-bytes ( script cell -- script )
    bsv-num op-split op-swap op-cat ;

: shake-roll-depth ( script cell -- script ) { code depth -- }
    depth 0= if code else
        depth 1 = if code op-swap else
            depth 2 = if code op-rot else code depth bsv-num op-roll then
        then
    then ;

: shake-rotate-lane ( script cell -- script ) { code bits -- }
    bits 0= if code else
        bits 8 mod 0= if code bits 8 / shake-rotate-bytes else
            bits 48 > if
                code op-dup op-cat 64 bits - bsv-num op-rshift op-8 op-split op-nip
            else
                code op-dup op-cat bits bsv-num op-lshift op-8 op-split op-drop
            then
        then
    then ;

: shake-row-pack ( script -- script )
    op-cat op-cat op-cat op-cat ;

: shake-row-split ( script -- script )
    op-8 op-split op-8 op-split op-8 op-split op-8 op-split ;

: shake-theta ( script -- script )
    ( Five column parities are computed as one row. )
    op-2dup op-xor op-3 op-pick op-xor op-4 op-pick op-xor op-5 op-pick op-xor
    op-dup 8 shake-rotate-bytes
    ( Use the two resident masks to implement five independent one-bit rotates. )
    op-dup op-1 op-lshift op-8 op-pick op-and op-swap
    63 bsv-num op-rshift op-9 op-pick op-and op-or op-swap
    32 shake-rotate-bytes op-xor
    bsv-empty op-swap op-over op-xor op-toaltstack 4 bsv-repeat-code bsv-cat-code op-xor
    shake-row-split
    bsv-empty op-fromaltstack shake-row-split 4 bsv-repeat-code bsv-cat-code ;

: shake-chi ( script -- script )
    shake-row-pack op-dup 8 shake-rotate-bytes op-invert op-over
    16 shake-rotate-bytes op-and op-xor ;

( FIPS 202 rho offsets, indexed by x and then y. )
: shake-rho-offsets ( -- bytes )
    bytes-hex 0024032912
    bytes-hex 012c0a2d02 bytes-cat
    bytes-hex 3e062b0f3d bytes-cat
    bytes-hex 1c37191538 bytes-cat
    bytes-hex 1b1427080e bytes-cat ;

( Invert pi, which maps source x,y to y,2x+3y mod 5. )
: shake-pi-source ( cell cell -- cell cell ) { x y -- }
    y x 3 * - 15 + 3 * 5 mod x ;

: shake-lane-position ( bytes cell -- cell ) { lanes lane | position -- }
    -1 to position
    lanes OP_SIZE nip 0 ?do
        lanes i bytes-index lane = if i to position then
    loop
    position 0 >= OP_VERIFY
    position ;

: shake-remove-lane ( bytes cell -- bytes )
    OP_SPLIT 1 OP_SPLIT swap drop bytes-cat ;

( The layout holds the unused source lanes by x+5y, from bottom to top.
  In rho/pi, the already-selected lanes for this row sit above that layout. )
: shake-rho-pi-row ( script bytes cell cell -- script bytes )
    { code lanes row advance | source-x source-y position bits -- }
    5 0 do
        i row shake-pi-source to source-y to source-x
        lanes source-y 5 * source-x + shake-lane-position to position
        code lanes OP_SIZE nip 1- position - i + shake-roll-depth
        shake-rho-offsets source-x 5 * source-y + bytes-index 64 advance - + 64 mod to bits
        bits shake-rotate-lane to code
        lanes position shake-remove-lane to lanes
    loop
    code shake-chi lanes ;

: shake-before-iota ( script cell -- script bytes ) { code advance -- }
    code shake-theta
    ( Rows are on the stack in order 2 4 3 1 0 to shorten rho/pi rolls. )
    bytes-hex 0a0b0c0d0e14151617180f1011121305060708090001020304
    0 advance shake-rho-pi-row ;

: shake-after-iota ( script bytes cell -- script ) { code lanes advance -- }
    code op-toaltstack lanes 1 advance shake-rho-pi-row swap op-toaltstack swap
    3 advance shake-rho-pi-row swap op-toaltstack swap
    4 advance shake-rho-pi-row swap op-toaltstack swap
    2 advance shake-rho-pi-row drop
    op-fromaltstack op-fromaltstack op-fromaltstack op-fromaltstack ;

: shake-round-constant ( cell -- bytes ) { round -- }
    bytes-hex 00000000000000010000000000008082800000000000808a8000000080008000000000000000808b000000008000000180000000800080818000000000008009
    bytes-hex 000000000000008a00000000000000880000000080008009000000008000000a000000008000808b800000000000008b80000000000080898000000000008003
    bytes-cat
    bytes-hex 80000000000080028000000000000080000000000000800a800000008000000a8000000080008081800000000000808000000000800000018000000080008008
    bytes-cat round 8 * 8 bytes-slice ;

: shake-iota-mask ( script bytes -- script ) { code mask | digit -- }
    mask OP_SIZE nip 1 = if
        mask 0 bytes-index to digit
        digit 1 >= digit 16 <= and if code digit bsv-num else code mask bsv-push then
    else code mask bsv-push then ;

: shake-orient-constant ( bytes cell -- bytes )
    { lane right | oriented:bytes whole part -- }
    right 8 / to whole
    right 8 mod to part
    8 0 do
        oriented
        lane i whole - 8 + 8 mod bytes-index part rshift
        lane i whole - 7 + 8 mod bytes-index 8 part - lshift 255 and or
        cell>byte bytes-cat to oriented
    loop
    oriented ;

: shake-row-mask ( script bytes -- script ) { code lane | reversed:bytes -- }
    ( NUM2BIN zero-extends the little-endian lane mask across the row. )
    8 0 do lane i 1 bytes-slice reversed bytes-cat to reversed loop
    code reversed bsv-num-be 40 bsv-num op-num2bin op-xor ;

: shake-iota ( script bytes cell -- script )
    { code lane orientation | start end full:script narrow:script -- }
    lane orientation shake-orient-constant to lane
    bsv-empty lane shake-row-mask to full
    8 to start
    8 0 do
        lane i bytes-index if
            start 8 = if i to start then
            i 1+ to end
        then
    loop
    bsv-empty start if start bsv-num op-split then
    end start - bsv-num op-split op-swap
    lane start end start - bytes-slice shake-iota-mask op-xor op-swap op-cat
    start if op-cat then to narrow
    code narrow script-size full script-size < if narrow else full then bsv-cat-code ;

: shake-round-parts ( cell -- script script ) { advance -- }
    bsv-empty advance shake-before-iota
    bsv-empty swap advance shake-after-iota ;

: shake-rounds ( script -- script )
    { code | before4:script after4:script before12:script after12:script before:script after:script orientation -- }
    4 shake-round-parts to after4 to before4
    12 shake-round-parts to after12 to before12
    24 0 do
        ( Theta and chi commute with rotating all lanes by the same amount.
          Each pair of rounds advances by 16 bits, so the last round restores orientation. )
        i 2 mod if 12 before12 after12 else 4 before4 after4 then
        to after to before orientation + 64 mod to orientation
        code before bsv-cat-code i shake-round-constant orientation shake-iota
        after bsv-cat-code to code
    loop
    code ;

: shake-permutation ( script -- script )
    ( Low-bit mask and its complement sit below the five rows. )
    op-0 op-7 op-num2bin op-1 op-cat 5 bsv-tile-top op-dup op-invert op-rot
    bsv-empty 40 bsv-num op-split 4 bsv-repeat-code bsv-cat-code
    ( Reorder rows from 0 1 2 3 4 to 2 4 3 1 0. )
    op-rot op-swap op-rot op-3 op-roll op-4 op-roll
    shake-rounds
    ( Restore the canonical row order after 24 rounds. )
    op-swap op-4 op-roll op-3 op-roll op-4 op-roll
    shake-row-pack op-nip op-nip ;

: shake-add-byte-mask ( script bytes -- script ) { code pattern -- }
    code pattern bsv-push 136 pattern OP_SIZE nip / bsv-tile-top ;

: shake-byte-masks ( script -- script )
    op-toaltstack
    bytes-hex 00ff shake-add-byte-mask
    bytes-hex 0000ffff shake-add-byte-mask
    bytes-hex 00000000ffffffff shake-add-byte-mask
    op-fromaltstack ;

: shake-byte-swap-step ( script cell cell -- script ) { code shift depth -- }
    code op-dup op-dup shift bsv-num op-rshift op-xor
    depth bsv-num op-pick op-and op-dup shift bsv-num op-lshift op-xor op-xor ;

: shake-reverse-rate ( script cell -- script ) { code above -- }
    code 8 above 4 + shake-byte-swap-step
    16 above 3 + shake-byte-swap-step
    32 above 2 + shake-byte-swap-step ;

: shake-pad ( script cell -- script ) { code size -- }
    code size 9 >= if
        bytes-hex 1f bsv-push size 2 - shake-zero-bytes op-cat bytes-hex 80 bsv-push op-cat
    else
        size 1 = if bytes-hex 9f else
            bytes-hex 1f bytes-hex 00 size 2 - bytes-repeat bytes-cat bytes-hex 80 bytes-cat
        then
        bsv-push
    then op-cat ;

: shake-rate-with-capacity ( script cell -- script )
    shake-reverse-rate 64 shake-zero-bytes op-cat ;

: shake-absorb-first ( script script -- script ) { code permutation -- }
    code 136 bsv-num op-split op-toaltstack 0 shake-rate-with-capacity
    permutation bsv-cat-code op-fromaltstack op-swap ;

: shake-absorb-next ( script script -- script ) { code permutation -- }
    code op-swap 136 bsv-num op-split op-toaltstack 1 shake-rate-with-capacity
    op-xor permutation bsv-cat-code op-fromaltstack op-swap ;

: shake-squeeze-next ( script script -- script ) { code permutation -- }
    code op-dup 136 bsv-num op-split op-drop 2 shake-reverse-rate
    op-rot op-swap op-cat op-swap permutation bsv-cat-code ;

( At execution, replace the exact-size message with the requested digest. )
: ml-dsa-shake256 ( script cell cell -- script )
    { code message-bytes output-bytes | final-size extra-squeeze permutation:script
      absorb:script squeeze:script -- }
    message-bytes 0 >= OP_VERIFY output-bytes 1 >= OP_VERIFY
    bsv-empty shake-permutation to permutation
    bsv-empty permutation shake-absorb-next to absorb
    bsv-empty permutation shake-squeeze-next to squeeze
    code op-size message-bytes bsv-num op-numequalverify shake-byte-masks
    136 message-bytes 136 mod - shake-pad
    message-bytes 136 < if
        0 shake-rate-with-capacity permutation bsv-cat-code
    else
        permutation shake-absorb-first to code
        message-bytes 136 / 0 do code absorb bsv-cat-code to code loop
        code op-nip
    then to code
    output-bytes 1- 136 / to extra-squeeze
    extra-squeeze if
        code op-0 op-swap to code
        extra-squeeze 0 do code squeeze bsv-cat-code to code loop
    then
    output-bytes 1- 136 mod 1+ to final-size
    code 136 bsv-num op-split op-drop extra-squeeze if 1 else 0 then shake-reverse-rate
    final-size 136 <> if final-size bsv-num op-split op-drop then
    extra-squeeze if op-cat then
    op-nip op-nip op-nip ;
