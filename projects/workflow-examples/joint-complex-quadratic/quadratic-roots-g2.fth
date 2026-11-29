\ Exact x*x-k certificate diamond; build-only words use the existing Forth evaluator.
: v-task ( -- bytes ) bytes-hex 7461736b ;
: v-ki ( -- bytes ) bytes-hex 6b69 ;
: v-kc ( -- bytes ) bytes-hex 6b63 ;
: v-l1 ( -- bytes ) bytes-hex 6c31 ;
: v-r1 ( -- bytes ) bytes-hex 7231 ;
: v-l2 ( -- bytes ) bytes-hex 6c32 ;
: v-r2 ( -- bytes ) bytes-hex 7232 ;
: v-n ( -- bytes ) bytes-hex 6e ;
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
: word-bind ( -- bytes ) bytes-hex 73616d652d706f6c796e6f6d69616c ;
: word-isolate ( -- bytes ) bytes-hex 69736f6c6174652d726f6f7473 ;
: word-count ( -- bytes ) bytes-hex 65786163742d726f6f742d636f756e74 ;
: party ( -- bytes ) bytes-hex 41 ;
: formula-source ( -- bytes ) bytes-hex 7175616472617469632d726f6f74732d666f726d756c61732e667468 ;
: port-task ( -- bytes ) bytes-hex 7461736b ;
: port-ki ( -- bytes ) bytes-hex 6b69 ;
: port-kc ( -- bytes ) bytes-hex 6b63 ;
: port-l1 ( -- bytes ) bytes-hex 6c31 ;
: port-r1 ( -- bytes ) bytes-hex 7231 ;
: port-l2 ( -- bytes ) bytes-hex 6c32 ;
: port-r2 ( -- bytes ) bytes-hex 7232 ;
: port-n ( -- bytes ) bytes-hex 6e ;
: port-out ( -- bytes ) bytes-hex 6f7574 ;
: port-left ( -- bytes ) bytes-hex 6c656674 ;
: port-right ( -- bytes ) bytes-hex 7269676874 ;

: cpn-graph ( -- )
    v-task 2 2 cpn-place
    v-ki 0 4 cpn-place
    v-kc 0 4 cpn-place
    v-l1 -3 3 cpn-place
    v-r1 -3 3 cpn-place
    v-l2 -3 3 cpn-place
    v-r2 -3 3 cpn-place
    v-n 0 4 cpn-place
    ev-a-ab evidence-place  ev-b evidence-place
    ev-a-ac evidence-place  ev-c evidence-place
    ev-ab evidence-place  ev-ac evidence-place  ev-next evidence-place

    node-a-ab word-bind party formula-source transition
    port-task v-task arc  port-ki v-ki arc  port-kc v-kc arc  port-out ev-a-ab out-arc
    node-b word-isolate party formula-source transition
    port-ki v-ki arc  port-l1 v-l1 arc  port-r1 v-r1 arc  port-l2 v-l2 arc  port-r2 v-r2 arc  port-out ev-b out-arc
    node-a-ac word-bind party formula-source transition
    port-task v-task arc  port-ki v-ki arc  port-kc v-kc arc  port-out ev-a-ac out-arc
    node-c word-count party formula-source transition
    port-kc v-kc arc  port-n v-n arc  port-out ev-c out-arc

    node-ab join
    port-left ev-a-ab arc  port-right ev-b arc  port-out ev-ab out-arc
    node-ac join
    port-left ev-a-ac arc  port-right ev-c arc  port-out ev-ac out-arc
    node-next join
    port-left ev-ab arc  port-right ev-ac arc  port-out ev-next out-arc

    port-task v-task sharing  port-ki v-ki sharing  port-kc v-kc sharing ;
