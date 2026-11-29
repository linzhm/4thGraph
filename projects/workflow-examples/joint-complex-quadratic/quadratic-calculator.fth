\ One source-bound integer-coefficient quadratic over a shared complex input.
\ These are existing Forth build-time words, not Bitcoin Script opcodes.
: z-re ( -- bytes ) bytes-hex 7a5f7265 ;
: z-im ( -- bytes ) bytes-hex 7a5f696d ;
: coefficient-a ( -- bytes ) bytes-hex 61 ;
: coefficient-b ( -- bytes ) bytes-hex 62 ;
: coefficient-c ( -- bytes ) bytes-hex 63 ;
: port-re ( -- bytes ) bytes-hex 7265 ;
: port-im ( -- bytes ) bytes-hex 696d ;
: port-a ( -- bytes ) bytes-hex 61 ;
: port-b ( -- bytes ) bytes-hex 62 ;
: port-c ( -- bytes ) bytes-hex 63 ;
: real-node ( -- bytes ) bytes-hex 7265616c ;
: imag-node ( -- bytes ) bytes-hex 696d6167 ;
: real-word ( -- bytes ) bytes-hex 7175616472617469632d7265616c ;
: imag-word ( -- bytes ) bytes-hex 7175616472617469632d696d6167 ;
: party ( -- bytes ) bytes-hex 41 ;
: source ( -- bytes ) bytes-hex 7175616472617469632d63616c63756c61746f722d666f726d756c61732e667468 ;

: cpn-graph ( -- )
    z-re -10 10 cpn-place
    z-im -10 10 cpn-place
    coefficient-a -1000000 1000000 cpn-place
    coefficient-b -1000000 1000000 cpn-place
    coefficient-c -1000000 1000000 cpn-place

    real-node real-word party source transition
    port-re z-re arc  port-im z-im arc
    port-a coefficient-a arc  port-b coefficient-b arc  port-c coefficient-c arc

    imag-node imag-word party source transition
    port-re z-re arc  port-im z-im arc
    port-a coefficient-a arc  port-b coefficient-b arc  port-c coefficient-c arc

    port-re z-re sharing  port-im z-im sharing
    port-a coefficient-a sharing  port-b coefficient-b sharing  port-c coefficient-c sharing ;
