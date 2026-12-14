REQUIRE stdlib/stark-sha256.fth

( Stwo BLAKE2s words use fixed-width little-endian bytes. )
: stwo-add-word ( script -- script )
    stark-le-unsigned op-swap stark-le-unsigned op-add
    4294967296 bsv-num op-mod 4 stark-unsigned-le
;

( Decode three unsigned LE32 words and wrap once. )
: stwo-add-three-words ( script -- script )
    stark-le-unsigned op-swap stark-le-unsigned op-add
    op-swap stark-le-unsigned op-add
    4294967296 bsv-num op-mod 4 stark-unsigned-le
;

: stwo-ror-bytes ( script cell -- script )
    bsv-num op-split op-swap op-cat
;

: stwo-ror-bits ( script cell cell -- script ) { script low high -- }
    script stark-le-unsigned op-dup low bsv-num op-mod high bsv-num op-mul
    op-swap low bsv-num op-div op-add 4 stark-unsigned-le
;

: stwo-ror-16 ( script -- script ) 2 stwo-ror-bytes ;
: stwo-ror-12 ( script -- script ) 4096 1048576 stwo-ror-bits ;
: stwo-ror-8  ( script -- script ) 1 stwo-ror-bytes ;
: stwo-ror-7  ( script -- script ) 128 33554432 stwo-ror-bits ;
: stwo-encode-m31 ( script -- script ) 4 stark-unsigned-le ;
