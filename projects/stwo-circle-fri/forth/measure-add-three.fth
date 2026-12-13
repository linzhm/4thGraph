( Benchmark fragment. Decode three unsigned LE32 words and wrap once. )
: stwo-add-three-words ( script -- script )
    stark-le-unsigned op-swap stark-le-unsigned op-add
    op-swap stark-le-unsigned op-add
    4294967296 bsv-num op-mod 4 stark-unsigned-le
;
