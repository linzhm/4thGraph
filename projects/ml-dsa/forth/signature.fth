REQUIRE stdlib/script-fragments.fth

: ml-dsa-check-wire-size ( script cell -- script )
    swap op-size swap bsv-num op-numequalverify ;

: ml-dsa-split-signature ( script cell cell cell -- script )
    { prefix signature-bytes challenge-bytes response-bytes -- }
    prefix signature-bytes ml-dsa-check-wire-size
    challenge-bytes bsv-num op-split response-bytes bsv-num op-split ;

: ml-dsa-append-response-mask ( script bytes cell -- script )
    rot rot bsv-push swap bsv-tile-top ;

: ml-dsa-trim-response-number ( script cell -- script )
    { prefix width -- }
    prefix width 1+ bsv-num op-num2bin width bsv-num op-split op-drop ;

: ml-dsa-check-response-bounds ( script cell -- script )
    { prefix width -- }
    ( Runtime stack: original z, guard mask, lower bound, upper bound,
      and a response copy on the alt stack. The guard stops cross-lane borrows. )
    prefix op-fromaltstack op-dup op-4 op-pick op-or script-le-unsigned
    ( Clear-guard lanes require their low bits to reach beta + 1. )
    op-dup op-4 op-pick op-sub width ml-dsa-trim-response-number
    op-2 op-pick op-or op-5 op-pick op-and op-5 op-pick op-equalverify
    ( Set-guard lanes require their low bits to stay below gamma1 - beta. )
    op-2 op-pick op-sub width ml-dsa-trim-response-number
    op-and op-3 op-pick op-and script-le-unsigned
    op-0 op-numequalverify op-2drop op-drop ;

: ml-dsa-response-mask ( cell cell -- bytes )
    { value bits -- }
    bits 18 = if
        ( Four 18-bit fields fill nine bytes. Split at bit 40 to keep
          each part within an ordinary build-time Forth cell. )
        value value 18 lshift or value 15 and 36 lshift or 5 cell>le-bytes
        value 4 rshift value 14 lshift or 4 cell>le-bytes bytes-cat
    else
        ( Two 20-bit fields fill five bytes. )
        value value 20 lshift or 5 cell>le-bytes
    then ;

: ml-dsa-check-packed-response ( script cell cell cell cell -- script )
    { prefix width bits gamma1 norm-limit | periods -- }
    width bits 18 = if 9 else 5 then / to periods
    prefix width ml-dsa-check-wire-size op-dup op-toaltstack
    ( Scale a shared packed unit to fill each lane independently. The
      guard sets the sign bit of the final byte, so trim its extra byte. )
    1 bits ml-dsa-response-mask periods ml-dsa-append-response-mask op-bin2num
    op-dup gamma1 bsv-num op-mul width ml-dsa-trim-response-number
    op-over gamma1 norm-limit - 1+ bsv-num op-mul
    op-rot norm-limit bsv-num op-mul
    width ml-dsa-check-response-bounds ;

: ml-dsa-check-response-44 ( script -- script )
    2304 18 131072 130994 ml-dsa-check-packed-response ;

: ml-dsa-check-response-65 ( script -- script )
    3200 20 524288 524092 ml-dsa-check-packed-response ;

: ml-dsa-check-response-87 ( script -- script )
    4480 20 524288 524168 ml-dsa-check-packed-response ;

: ml-dsa-read-endpoints ( script cell -- script )
    bsv-empty op-1 op-split op-swap script-le-unsigned op-swap
    swap 1- script-append-repeated script-le-unsigned ;

: ml-dsa-check-endpoint-pair ( script cell -- script )
    tuck bsv-num op-pick swap bsv-num op-pick op-lessthanorequal op-verify ;

: ml-dsa-check-ordered-endpoints ( script cell -- script )
    { prefix rows -- }
    ( Start at the deeper endpoints. The final two are already on top. )
    prefix rows 2 ?do
        rows i - 1+ ml-dsa-check-endpoint-pair
    loop
    op-2dup op-lessthanorequal op-verify ;

: ml-dsa-check-hint-padding ( script cell -- script )
    bsv-num op-roll op-swap op-split
    ( Byte equality rejects signed-magnitude negative zero as padding. )
    op-size op-0 op-swap op-num2bin op-equalverify
    op-size op-swap op-toaltstack ;

: ml-dsa-interleave-hint-indices ( script -- script )
    ( The row bytes are on the main stack and the occupied index bytes
      are on the altstack. Save the occupied length in bytes. )
    op-fromaltstack op-size op-2 op-mul op-toaltstack
    128 bsv-interleave-bytes ;

: ml-dsa-check-hint-index-order ( script -- script )
    ( Add the guard bit to each 16-bit global index. Subtract its
      predecessor and one, except at the first index. With indices at
      most 2047, this cannot borrow across lanes. The guard stays set
      exactly where strict order holds. At most 80 lanes are occupied,
      so the last lane has zero index and predecessor. Subtracting one
      clears its sign bit, keeping the positive result within 256 bytes. )
    op-dup bytes-hex 0080 bsv-push 128 bsv-tile-top op-tuck op-or script-le-unsigned
    op-2 op-pick op-16 op-rshift op-bin2num op-sub
    bytes-hex 0100 bsv-push 128 bsv-tile-top op-16 op-rshift op-bin2num op-sub
    256 bsv-num op-num2bin op-over op-and op-fromaltstack
    ( Compare the guard bits only where hints are present, then discard
      the padding after the last index. An empty list needs no branch. )
    op-tuck op-split op-drop op-rot op-2 op-pick op-split op-drop
    op-equalverify op-split op-drop ;

: ml-dsa-build-sparse-indices ( script cell cell -- script )
    { prefix rows weight -- }
    ( Keep a vector of ones and a sum above the intermediate endpoints.
      Each endpoint increments all subsequent row tags by one. At most
      seven endpoints contribute, so no addition carries to another byte.
      The interleave pads the sum if all tags are zero. )
    prefix op-drop op-1 weight bsv-tile-top op-0
    rows 1 ?do
        op-rot op-8 op-mul op-2 op-pick op-swap op-rshift op-bin2num op-add
    loop
    op-nip ml-dsa-interleave-hint-indices ml-dsa-check-hint-index-order ;

: ml-dsa-decode-hints ( script cell cell -- script )
    { prefix rows weight -- }
    prefix rows weight + ml-dsa-check-wire-size weight bsv-num op-split
    rows ml-dsa-read-endpoints op-dup weight bsv-num op-lessthanorequal op-verify
    rows ml-dsa-check-ordered-endpoints rows ml-dsa-check-hint-padding
    rows weight ml-dsa-build-sparse-indices ;

: ml-dsa-decode-signature-44 ( script -- script )
    2420 32 2304 ml-dsa-split-signature
    4 80 ml-dsa-decode-hints op-toaltstack ml-dsa-check-response-44 op-fromaltstack ;

: ml-dsa-decode-signature-65 ( script -- script )
    3309 48 3200 ml-dsa-split-signature
    6 55 ml-dsa-decode-hints op-toaltstack ml-dsa-check-response-65 op-fromaltstack ;

: ml-dsa-decode-signature-87 ( script -- script )
    4627 64 4480 ml-dsa-split-signature
    8 75 ml-dsa-decode-hints op-toaltstack ml-dsa-check-response-87 op-fromaltstack ;

: ml-dsa-decode-signature ( script cell -- script )
    ( Profile ID is selected by the validated public-key width. )
    dup 44 = if drop ml-dsa-decode-signature-44 else
        dup 65 = if drop ml-dsa-decode-signature-65 else
            87 = if ml-dsa-decode-signature-87 else op-return then
        then
    then ;
