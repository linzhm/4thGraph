REQUIRE BSV
REQUIRE ../versions/evidence-2026-11/closed-single-71774e9/forth-fixtures/verifier-complete.fth

( Literal-only insert codec for 1..16 bytes. At most 16 bytes cannot have
  an earlier non-overlapping 16-byte seed; the three-byte frame is derived. )
: literal-small-program ( bytes -- script )
    OP_SIZE dup 0= IF 0 verify THEN
    dup 16 > IF 0 verify THEN
    cell>byte bytes-hex 0000 bytes-cat swap bytes-cat
    bsv-empty swap bsv-push
    op-dup op-3 op-split op-swap op-bin2num op-split op-0 op-equalverify ;

( This fixture pins CompactSize encoding to the independently checked length.
  The verifier itself is built by the linked Forth entry in this same build. )
: generated-verifier-literal16 ( -- script )
    fixture-verifier-lock dup script-size 256635 = verify script>bytes
    bytes-hex fe7bea0300 swap bytes-cat
    16 OP_SPLIT drop literal-small-program ;

( Literal-only framing for a caller-proven no-reference field fragment.
  This word emits no copying plan; validity of that assumption is external. )
: literal-program ( bytes -- script )
    OP_SIZE dup 0= IF 0 verify THEN
    dup 8388608 < 0= IF 0 verify THEN
    3 cell>le-bytes swap bytes-cat
    bsv-empty swap bsv-push
    op-dup op-3 op-split op-swap op-bin2num op-split op-0 op-equalverify ;

: generated-verifier-literal512 ( -- script )
    fixture-verifier-lock dup script-size 256635 = verify script>bytes
    bytes-hex fe7bea0300 swap bytes-cat
    512 OP_SPLIT drop literal-program ;
