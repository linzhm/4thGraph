\ A logical assertion diamond. Output places are evidence, not Python Booleans.
\ BYTES-HEX and these build-time constructors use the existing Forth evaluator.

: z-re ( -- bytes ) bytes-hex 7a5f7265 ;
: z-im ( -- bytes ) bytes-hex 7a5f696d ;
: w-re ( -- bytes ) bytes-hex 775f7265 ;
: w-im ( -- bytes ) bytes-hex 775f696d ;
: ev-a-ab ( -- bytes ) bytes-hex 65765f615f6162 ;
: ev-b ( -- bytes ) bytes-hex 65765f62 ;
: ev-a-ac ( -- bytes ) bytes-hex 65765f615f6163 ;
: ev-c ( -- bytes ) bytes-hex 65765f63 ;
: ev-ab ( -- bytes ) bytes-hex 65765f6162 ;
: ev-ac ( -- bytes ) bytes-hex 65765f6163 ;
: ev-next ( -- bytes ) bytes-hex 65765f6e657874 ;
: node-a-ab ( -- bytes ) bytes-hex 615f6162 ;
: node-b ( -- bytes ) bytes-hex 62 ;
: node-a-ac ( -- bytes ) bytes-hex 615f6163 ;
: node-c ( -- bytes ) bytes-hex 63 ;
: node-ab ( -- bytes ) bytes-hex 6162 ;
: node-ac ( -- bytes ) bytes-hex 6163 ;
: node-next ( -- bytes ) bytes-hex 6e657874 ;
: word-a ( -- bytes ) bytes-hex 61 ;
: word-b ( -- bytes ) bytes-hex 62 ;
: word-c ( -- bytes ) bytes-hex 63 ;
: party ( -- bytes ) bytes-hex 41 ;
: source ( -- bytes ) bytes-hex 6469616d6f6e642d666f726d756c61732e667468 ;
: port-re ( -- bytes ) bytes-hex 7265 ;
: port-im ( -- bytes ) bytes-hex 696d ;
: port-out ( -- bytes ) bytes-hex 6f7574 ;
: port-left ( -- bytes ) bytes-hex 6c656674 ;
: port-right ( -- bytes ) bytes-hex 7269676874 ;

: cpn-graph ( -- )
    z-re -10 10 cpn-place
    z-im -10 10 cpn-place
    w-re -10 10 cpn-place
    w-im -10 10 cpn-place
    ev-a-ab evidence-place
    ev-b evidence-place
    ev-a-ac evidence-place
    ev-c evidence-place
    ev-ab evidence-place
    ev-ac evidence-place
    ev-next evidence-place

    node-a-ab word-a party source transition
    port-re z-re arc  port-im z-im arc  port-out ev-a-ab out-arc
    node-b word-b party source transition
    port-re z-re arc  port-im z-im arc  port-out ev-b out-arc
    node-a-ac word-a party source transition
    port-re w-re arc  port-im w-im arc  port-out ev-a-ac out-arc
    node-c word-c party source transition
    port-re w-re arc  port-im w-im arc  port-out ev-c out-arc

    node-ab join
    port-left ev-a-ab arc  port-right ev-b arc  port-out ev-ab out-arc
    node-ac join
    port-left ev-a-ac arc  port-right ev-c arc  port-out ev-ac out-arc
    node-next join
    port-left ev-ab arc  port-right ev-ac arc  port-out ev-next out-arc

    port-re z-re sharing
    port-im z-im sharing
    port-re w-re sharing
    port-im w-im sharing ;
