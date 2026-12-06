REQUIRE BSV

( Keccak-f state is 25 big-endian lanes of eight bytes. Each round
  alternates physical indices x+5y and y+5x so pi is five small shuffles. )

( FIPS 202 rho offsets, indexed by x and then y. )
: shake-rho-offsets ( -- bytes )
    bytes-hex 0024032912
    bytes-hex 012c0a2d02 bytes-cat
    bytes-hex 3e062b0f3d bytes-cat
    bytes-hex 1c37191538 bytes-cat
    bytes-hex 1b1427080e bytes-cat ;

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

: shake-packed-lane-mask ( cell -- bytes )
    if bytes-hex ffffffffffffffff else bytes-hex 0000000000000000 then ;

: shake-packed-low-mask ( cell -- bytes ) { count -- }
    bytes-empty
    8 0 do
        count 56 i 8 * - - 0 max 8 min
        1 swap lshift 1- cell>byte bytes-cat
    loop
    25 bytes-repeat ;

: shake-packed-rho-mask ( cell cell -- bytes ) { axis stage | offsets:bytes -- }
    shake-rho-offsets to offsets
    bytes-empty
    25 0 do
        i 5 mod i 5 / axis if swap then
        swap 5 * + offsets swap bytes-index
        52 + 64 mod stage rshift 1 and shake-packed-lane-mask bytes-cat
    loop ;

( Pi preserves one physical coordinate. Inside each group of five lanes,
  realize x -> 2x+3y mod 5 with exchanges at distances 1, 2, 1.
  For each y, three bitsets identify the larger index of each pair. )
: shake-packed-pi-mask ( cell cell -- bytes ) { axis stage | lane -- }
    bytes-empty
    25 0 do
        i 5 / i 5 mod axis if swap then to lane
        3 * stage + bytes-hex 101004140c08141012021812100c12 swap bytes-index
        lane rshift 1 and shake-packed-lane-mask bytes-cat
    loop ;

: shake-packed-tail-mask ( cell -- bytes ) { lanes -- }
    bytes-hex 00 5 lanes - 8 * bytes-repeat bytes-hex ff lanes 8 * bytes-repeat
    bytes-cat 5 bytes-repeat ;

( Mask slots counted from the top of the bank.
  0 selects the low bit of each lane. 1..12 interleave rho selectors
  and retained low bits. 13..15 encode pi. 16 selects column heads.
  17..22 and 23..25 hold the transposed rho selectors and pi masks.
  26..27 select the last one or two lanes of each row. )
: shake-packed-masks ( -- bytes )
    { -- }
    1 shake-packed-low-mask
    6 0 do
        0 i shake-packed-rho-mask bytes-cat
        64 1 i lshift - shake-packed-low-mask bytes-cat
    loop
    3 0 do 0 i shake-packed-pi-mask bytes-cat loop
    bytes-hex ffffffffffffffff bytes-hex 00 32 bytes-repeat bytes-cat 5 bytes-repeat bytes-cat
    6 0 do 1 i shake-packed-rho-mask bytes-cat loop
    3 0 do 1 i shake-packed-pi-mask bytes-cat loop
    1 shake-packed-tail-mask bytes-cat
    2 shake-packed-tail-mask bytes-cat ;

( Put the mask bank below the top item and preserve the caller's altstack. )
: shake-packed-mask-bank ( script -- script ) { code | masks:bytes -- }
    shake-packed-masks to masks
    code op-toaltstack
    28 0 do masks 27 i - 200 * 200 bytes-slice bsv-push-constant loop
    op-fromaltstack ;

: shake-packed-drop-masks ( script -- script )
    op-toaltstack bsv-empty op-2drop 14 bsv-repeat-code bsv-cat-code op-fromaltstack ;

( For bit pairs chosen by a resident mask, compute their XOR difference
  and apply it to both the low and high groups. )
: shake-mask-swap-step ( script cell cell -- script ) { code shift depth -- }
    code op-dup op-dup shift bsv-num op-rshift op-xor
    depth bsv-num op-pick op-and op-dup shift bsv-num op-lshift op-xor op-xor ;

( Select wrapped bits from the right shift, then keep the other bits
  from the left shift. The mask depth includes both staged vectors. )
: shake-packed-rotate-groups ( script cell cell cell -- script )
    { code left right depth -- }
    code op-dup left bsv-num op-lshift op-swap right bsv-num op-rshift
    op-over op-xor depth bsv-num op-pick op-and op-xor ;

: shake-packed-theta ( script cell cell -- script )
    { code axis above | next previous -- }
    code axis if
        ( Fold columns into the first lane of each group, then broadcast. )
        op-dup op-dup 64 bsv-num op-lshift op-xor
        op-dup 128 bsv-num op-lshift op-xor op-over 256 bsv-num op-lshift op-xor
        above 18 + bsv-num op-pick op-and
        op-dup op-dup 64 bsv-num op-rshift op-xor
        op-dup 128 bsv-num op-rshift op-xor op-over 256 bsv-num op-rshift op-xor op-nip
        320 to next 1280 to previous
    else
        ( All five copies of the column parity agree after folding the rows. )
        op-dup op-dup 200 320 bsv-rotl-bits op-xor
        op-dup 200 640 bsv-rotl-bits op-xor op-over 200 1280 bsv-rotl-bits op-xor
        64 to next 1536 to previous
    then
    op-dup 200 next bsv-rotl-bits 1 63 above 4 + shake-packed-rotate-groups
    op-swap 200 previous bsv-rotl-bits op-xor op-xor ;

: shake-packed-rho ( script cell cell -- script )
    { code axis above | shift select -- }
    code
    6 0 do
        1 i lshift to shift
        axis if i 17 + else i 2 * 1+ then to select
        ( Split selected lanes into the part that shifts and the part
          that wraps. XOR out the originals and XOR in both parts. )
        op-dup above select + 2 + bsv-num op-pick op-and
        op-dup above i 2 * + 5 + bsv-num op-pick op-and op-2dup op-xor
        64 shift - bsv-num op-rshift op-swap shift bsv-num op-lshift op-xor op-xor op-xor
    loop ;

: shake-packed-pi ( script cell cell -- script ) { code axis above | base stride -- }
    axis if 23 320 else 13 64 then to stride to base
    code
    3 0 do stride i 1 = if 2 * then above base + i + 2 + shake-mask-swap-step loop ;

: shake-packed-chi ( script cell cell -- script ) { code axis above -- }
    code op-dup
    axis if 200 320 bsv-rotl-bits else 64 256 above 29 + shake-packed-rotate-groups then
    op-invert op-over
    axis if 200 640 bsv-rotl-bits else 128 192 above 31 + shake-packed-rotate-groups then
    op-and op-xor ;

: shake-packed-round ( script cell cell -- script ) { code axis above -- }
    code axis above shake-packed-theta
    axis above shake-packed-rho
    axis above shake-packed-pi
    axis 1 xor above shake-packed-chi ;

( Phase 0 starts with lanes rotated right by 16 bits, phase 1 by 48.
  Each round advances by 12 bits, so the permutation flips phase.
  Above counts the items between the resident mask bank and the state. )
: shake-packed-permutation ( script cell cell -- script )
    { code phase above | orientation row-major:script column-major:script -- }
    bsv-empty 0 above shake-packed-round to row-major
    bsv-empty 1 above shake-packed-round to column-major
    phase 32 * 16 + to orientation
    24 0 do
        orientation 12 + 64 mod to orientation
        code i 2 mod if column-major else row-major then bsv-cat-code
        i shake-round-constant orientation shake-orient-constant
        bytes-hex 00 192 bytes-repeat bytes-cat bsv-xor-mask to code
    loop
    code ;
