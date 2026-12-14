REQUIRE stdlib/stark-sha256.fth

( Stwo BLAKE2s words use fixed-width little-endian bytes. )
: stwo-sum-two-words ( script -- script )
    stark-le-unsigned op-swap stark-le-unsigned op-add
;

: stwo-sum-three-words ( script -- script )
    stwo-sum-two-words
    op-swap stark-le-unsigned op-add
;

: stwo-wrap-word ( script -- script )
    4294967296 bsv-num op-mod 4 stark-unsigned-le
;

: stwo-add-word ( script -- script ) stwo-sum-two-words stwo-wrap-word ;
: stwo-add-three-words ( script -- script ) stwo-sum-three-words stwo-wrap-word ;

( The sum is nonnegative and below 2^34. The five-byte Script number fits. )
( Keep its low four bytes to reduce modulo 2^32. )
: stwo-add-word-low32 ( script -- script ) stwo-sum-two-words 4 stark-unsigned-le ;
: stwo-add-three-words-low32 ( script -- script ) stwo-sum-three-words 4 stark-unsigned-le ;

: stwo-ror-bytes ( script cell -- script )
    bsv-num op-split op-swap op-cat
;

: stwo-ror-bits ( script cell cell -- script ) { script low high -- }
    script stark-le-unsigned op-dup low bsv-num op-mod high bsv-num op-mul
    op-swap low bsv-num op-div op-add 4 stark-unsigned-le
;

( For 7 or 12 bits the unsigned quotient fits in eight signed bytes. )
: stwo-ror-window ( script cell -- script ) { script divisor -- }
    script op-dup op-cat stark-le-unsigned divisor bsv-num op-div
    8 bsv-num op-num2bin 4 bsv-num op-split op-drop
;

: stwo-ror-12-window ( script -- script ) 4096 stwo-ror-window ;
: stwo-ror-7-window ( script -- script ) 128 stwo-ror-window ;

: stwo-ror-16 ( script -- script ) 2 stwo-ror-bytes ;
: stwo-ror-12 ( script -- script ) 4096 1048576 stwo-ror-bits ;
: stwo-ror-8  ( script -- script ) 1 stwo-ror-bytes ;
: stwo-ror-7  ( script -- script ) 128 33554432 stwo-ror-bits ;
: stwo-encode-m31 ( script -- script ) 4 stark-unsigned-le ;
