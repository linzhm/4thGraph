REQUIRE stdlib/stark-sha256.fth

( Sibling comes first. A zero bit places the current digest on the left.
  OP_1 pushes the same single byte 01 as the internal node domain tag. )
: compact-parent ( script -- script )
    op-notif op-swap op-endif op-cat op-1 op-swap op-cat op-sha256
;

: verify-proof ( script cell script -- script )
    rot rot stark-packet-entry swap bsv-cat-code op-1
;
