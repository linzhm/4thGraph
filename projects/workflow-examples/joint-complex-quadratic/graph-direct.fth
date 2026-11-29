\ Direct in-memory CPN source. BYTES-HEX is the existing 4thGraph byte
\ literal extension; the named words keep this narrow profile readable.
\ The graph constructors are build-time words, not Bitcoin Script opcodes.

: z-re ( -- bytes ) bytes-hex 7a5f7265 ;
: z-im ( -- bytes ) bytes-hex 7a5f696d ;
: port-re ( -- bytes ) bytes-hex 7265 ;
: port-im ( -- bytes ) bytes-hex 696d ;
: a-real-node ( -- bytes ) bytes-hex 615f7265616c ;
: a-imag-node ( -- bytes ) bytes-hex 615f696d6167 ;
: b-real-node ( -- bytes ) bytes-hex 625f7265616c ;
: b-imag-node ( -- bytes ) bytes-hex 625f696d6167 ;
: a-real-word ( -- bytes ) bytes-hex 612d7265616c ;
: a-imag-word ( -- bytes ) bytes-hex 612d696d6167 ;
: b-real-word ( -- bytes ) bytes-hex 622d7265616c ;
: b-imag-word ( -- bytes ) bytes-hex 622d696d6167 ;
: party-a ( -- bytes ) bytes-hex 41 ;
: party-b ( -- bytes ) bytes-hex 42 ;
: a-source ( -- bytes ) bytes-hex 666f7274682f612e667468 ;
: b-source ( -- bytes ) bytes-hex 666f7274682f622e667468 ;

: cpn-graph ( -- )
    z-re -10 10 cpn-place
    z-im -10 10 cpn-place

    a-real-node a-real-word party-a a-source transition
    port-re z-re arc  port-im z-im arc
    a-imag-node a-imag-word party-a a-source transition
    port-re z-re arc  port-im z-im arc
    b-real-node b-real-word party-b b-source transition
    port-re z-re arc  port-im z-im arc
    b-imag-node b-imag-word party-b b-source transition
    port-re z-re arc  port-im z-im arc

    port-re z-re sharing
    port-im z-im sharing ;
