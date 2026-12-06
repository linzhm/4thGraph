REQUIRE ntt-bsv-transform.fth
REQUIRE ntt-bsv-packing.fth

( A biased inverse coefficient x is nonnegative and below 2^410.
  Let m be the ceiling of 2^440 divided by q. Then x*m divided by
  2^440 is at least x/q and exceeds it by less than 1/q. Its integer
  quotient is exact, even when the residue is q-1. Since q exceeds
  2^22, x*m is below 2^828 and fits in a pair of 416-bit lanes with
  a clear sign bit. )

: ntt-output-number-limit ( -- cell ) 10000 ;

: ntt-output-reciprocal ( -- bytes )
    { | remainder dividend -- }
    ( Divide the base-256 digits of 2^440 and round up the last digit. )
    1 to remainder
    bytes-empty
    55 0 do
        remainder 256 * to dividend
        dividend ntt-modulus mod to remainder
        dividend ntt-modulus / i 54 = remainder 0<> and if 1+ then
        cell>byte bytes-cat
    loop ;

: ntt-output-low-mask ( script cell cell -- script )
    { code width count -- }
    bsv-empty bytes-hex ff count bytes-repeat bytes-hex 00 width count - bytes-repeat bytes-cat bsv-push
    bsv-empty count ntt-packing-ones width count - ntt-packing-zeroes op-cat
    ntt-packing-shorter
    code swap bsv-cat-code ;

( Move the low three bytes of each lane into consecutive positions.
  Each power-of-two run is compacted in place before trimming its tail. )
: ntt-output-collapse ( script cell -- script )
    { code lanes | group runs width trim:script split:script -- }
    ntt-inverse-width to width
    lanes lanes negate and to group
    lanes group / to runs
    code
    8 0 do
        1 i lshift group < if
            op-dup width 3 - 1 i lshift * 8 * bsv-num op-lshift op-or
            width 2 i lshift * 6 i lshift ntt-output-low-mask
            lanes 2 i lshift / bsv-tile-top op-and
        then
    loop
    bsv-empty group 3 * bsv-num op-split op-drop to trim
    bsv-empty group width * bsv-num op-split op-swap trim bsv-cat-code op-toaltstack to split
    split runs 1- bsv-repeat-code bsv-cat-code trim bsv-cat-code
    bsv-empty op-fromaltstack op-swap op-cat runs 1- bsv-repeat-code bsv-cat-code ;

: ntt-reduce-packed-output ( script cell -- script )
    { code lanes | width bits size:script quotient:script -- }
    ntt-inverse-width to width
    width 8 * to bits
    lanes 0> lanes 2 mod 0= and
    lanes ntt-output-number-limit width / <= and OP_VERIFY
    bsv-empty width lanes * bsv-num op-num2bin to size
    ( Alternate lanes give each multiplication space for its carry bits.
      Both products use the same even-lane mask and multiplication factor. )
    code width 2 * width ntt-output-low-mask lanes 2 / bsv-tile-top
    ntt-output-reciprocal bsv-num-be op-3dup op-drop op-and
    op-dup op-4 op-pick op-xor
    bsv-empty op-bin2num op-2 op-pick op-mul size bsv-cat-code
    440 bsv-num op-lshift op-3 op-pick op-and to quotient
    bits bsv-num op-lshift quotient bsv-cat-code
    bits bsv-num op-rshift op-swap quotient bsv-cat-code
    ( A 55-byte shift of a two-lane product leaves 49 quotient bytes.
      Clear the next product's bytes before converting back to a number. )
    op-or width width 2 * 55 - ntt-output-low-mask lanes bsv-tile-top op-and
    op-bin2num ntt-modulus bsv-num op-mul
    op-nip op-nip op-swap op-bin2num op-swap op-sub size bsv-cat-code
    lanes ntt-output-collapse ;

( The residues are in coefficient order with rows interleaved.
  Transpose the two- or three-bit row index past the eight coefficient
  bits. For six rows, widen each coefficient to eight rows before
  transposing, and discard the resulting two zero rows. )
: ntt-transpose-output ( script cell -- script ) { code rows -- }
    code rows 6 = if
        ntt-degree 6 * ntt-packing-zeroes op-cat
        8 0 do 1 144 128 i rshift 24 ntt-packing-spread-stage loop
    then
    rows 4 = if
        8 0 do i i 2 + 3 10 ntt-transpose-step loop
    else
        8 0 do i i 3 + 3 11 ntt-transpose-step loop
        8 9 3 11 ntt-transpose-step
        9 10 3 11 ntt-transpose-step
        rows 6 = if ntt-degree rows 3 * * bsv-num op-split op-drop then
    then ;

( Limit each batch to an even number of 52-byte lanes. At 192 lanes,
  all numeric inputs and products fit in 9984 bytes, within the
  default node policy. Prepend coefficients in descending order so
  the completed batches are already in wire order. )
: ntt-write-rows ( script bytes cell -- script )
    { code order rows | batch -- }
    ntt-output-number-limit ntt-inverse-width / 2 / 2 * rows / to batch
    code ntt-degree bsv-num op-roll op-0
    order ntt-degree 0 do
        i batch mod 0= if swap op-0 swap then
        ntt-degree 1- i - 3 ntt-take
        swap op-3 op-pick op-add
        ntt-inverse-width rows * bsv-num op-num2bin op-swap op-cat
        swap
        i 1+ batch mod 0= i ntt-degree 1- = or if
            swap i batch mod 1+ rows * ntt-reduce-packed-output op-swap op-cat swap
        then
    loop
    drop op-nip rows ntt-transpose-output ;
