REQUIRE BSV

( SHAKE256 with a 136-byte rate and a 200-byte Keccak state.
  Bytes crossing the sponge boundary are little-endian within each lane.
  Internal lanes are big-endian and rotate right by 16 or 48 bits.
  Each permutation toggles this lane orientation. )

: shake-zero-bytes ( script cell -- script )
    swap op-0 swap bsv-num op-num2bin ;

: shake-roll-depth ( script cell -- script ) { code depth -- }
    depth 0= if code else
        depth 1 = if code op-swap else
            depth 2 = if code op-rot else code depth bsv-num op-roll then
        then
    then ;

: shake-row-pack ( script -- script )
    op-cat op-cat op-cat op-cat ;

: shake-row-split ( script -- script )
    op-8 op-split op-8 op-split op-8 op-split op-8 op-split ;

: shake-theta ( script -- script )
    ( Five column parities are computed as one row. )
    op-2dup op-xor op-3 op-pick op-xor op-4 op-pick op-xor op-5 op-pick op-xor
    op-dup 40 64 bsv-rotl-bits
    ( Replace the low bits of the left shift with the lane wrap bits. )
    op-dup op-1 op-lshift op-swap 63 bsv-num op-rshift op-over op-xor
    op-8 op-pick op-and op-xor op-swap
    40 256 bsv-rotl-bits op-xor
    bsv-empty op-swap op-over op-xor op-toaltstack 4 bsv-repeat-code bsv-cat-code op-xor
    shake-row-split
    bsv-empty op-fromaltstack shake-row-split 4 bsv-repeat-code bsv-cat-code ;

: shake-chi ( script -- script )
    shake-row-pack op-dup 40 64 bsv-rotl-bits op-invert op-over
    40 128 bsv-rotl-bits op-and op-xor ;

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
        8 bits bsv-rotl-bits to code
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

: shake-iota ( script bytes cell -- script ) { code lane orientation -- }
    code lane orientation shake-orient-constant bytes-hex 00 32 bytes-repeat bytes-cat
    bsv-xor-mask ;

: shake-round-parts ( cell -- script script ) { advance -- }
    bsv-empty advance shake-before-iota
    bsv-empty swap advance shake-after-iota ;

: shake-rounds ( script cell -- script )
    { code phase | before:script after:script orientation -- }
    12 shake-round-parts to after to before
    phase 32 * 16 + to orientation
    24 0 do
        ( Theta and chi commute with rotating all lanes by the same amount.
          Twenty-four 12-bit advances exchange the two halves of each lane. )
        orientation 12 + 64 mod to orientation
        code before bsv-cat-code i shake-round-constant orientation shake-iota
        after bsv-cat-code to code
    loop
    code ;

: shake-permutation ( script cell -- script ) { code phase -- }
    ( One mask selects the low bit of each lane. )
    code op-0 op-7 op-num2bin op-1 op-cat 5 bsv-tile-top op-swap
    bsv-empty 40 bsv-num op-split 4 bsv-repeat-code bsv-cat-code
    ( Reorder rows from 0 1 2 3 4 to 2 4 3 1 0. )
    op-rot op-swap op-rot op-3 op-roll op-4 op-roll
    phase shake-rounds
    ( Restore the canonical row order after 24 rounds. )
    op-swap op-4 op-roll op-3 op-roll op-4 op-roll
    shake-row-pack op-nip ;

: shake-add-byte-mask ( script bytes -- script ) { code pattern -- }
    code pattern bsv-push 136 pattern OP_SIZE nip / bsv-tile-top ;

: shake-byte-masks ( script -- script )
    op-toaltstack
    bytes-hex 00ff shake-add-byte-mask
    bytes-hex 000000000000ffff shake-add-byte-mask
    bytes-hex 00000000ffff0000 shake-add-byte-mask
    op-fromaltstack ;

: shake-byte-swap-step ( script cell cell -- script ) { code shift depth -- }
    code op-dup op-dup shift bsv-num op-rshift op-xor
    depth bsv-num op-pick op-and op-dup shift bsv-num op-lshift op-xor op-xor ;

: shake-rate-layout ( script cell cell -- script ) { code above phase -- }
    ( Reverse bytes inside each pair, then exchange two 2-byte groups.
      Lanes rotated 16 bits exchange groups 1 and 3. The 48-bit phase
      exchanges groups 0 and 2. Each conversion is its own inverse. )
    code 8 above 4 + shake-byte-swap-step
    32 above phase if 2 else 3 then + shake-byte-swap-step ;

: shake-pad ( script cell -- script ) { code size -- }
    code size 9 >= if
        bytes-hex 1f bsv-push size 2 - shake-zero-bytes op-cat bytes-hex 80 bsv-push op-cat
    else
        size 1 = if bytes-hex 9f else
            bytes-hex 1f bytes-hex 00 size 2 - bytes-repeat bytes-cat bytes-hex 80 bytes-cat
        then
        bsv-push
    then op-cat ;

: shake-rate-with-capacity ( script cell cell -- script )
    shake-rate-layout 64 shake-zero-bytes op-cat ;

: shake-absorb-first ( script script -- script ) { code permutation -- }
    code 136 bsv-num op-split op-toaltstack 0 0 shake-rate-with-capacity
    permutation bsv-cat-code op-fromaltstack op-swap ;

: shake-absorb-next ( script script cell -- script ) { code permutation phase -- }
    code op-swap 136 bsv-num op-split op-toaltstack 1 phase shake-rate-with-capacity
    op-xor permutation bsv-cat-code op-fromaltstack op-swap ;

: shake-squeeze-next ( script script cell -- script ) { code permutation phase -- }
    code op-dup 136 bsv-num op-split op-drop 2 phase shake-rate-layout
    op-rot op-swap op-cat op-swap permutation bsv-cat-code ;

( At execution, replace the exact-size message with the requested digest. )
: ml-dsa-shake256 ( script cell cell -- script )
    { code message-bytes output-bytes | final-size extra-squeeze phase
      phase16:script phase48:script -- }
    message-bytes 0 >= OP_VERIFY output-bytes 1 >= OP_VERIFY
    bsv-empty 0 shake-permutation to phase16
    bsv-empty 1 shake-permutation to phase48
    1 to phase
    code op-size message-bytes bsv-num op-numequalverify shake-byte-masks
    136 message-bytes 136 mod - shake-pad
    message-bytes 136 < if
        0 0 shake-rate-with-capacity phase16 bsv-cat-code
    else
        phase16 shake-absorb-first to code
        message-bytes 136 / 0 do
            code phase if phase48 else phase16 then phase shake-absorb-next to code
            phase 1 xor to phase
        loop
        code op-nip
    then to code
    output-bytes 1- 136 / to extra-squeeze
    extra-squeeze if
        code op-0 op-swap to code
        extra-squeeze 0 do
            code phase if phase48 else phase16 then phase shake-squeeze-next to code
            phase 1 xor to phase
        loop
    then
    output-bytes 1- 136 mod 1+ to final-size
    code 136 bsv-num op-split op-drop extra-squeeze if 1 else 0 then phase shake-rate-layout
    final-size 136 <> if final-size bsv-num op-split op-drop then
    extra-squeeze if op-cat then
    op-nip op-nip op-nip ;
