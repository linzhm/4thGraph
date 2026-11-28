( Standalone insert-codec base case: exactly 16 raw verifier-field bytes.
  No previous 16-byte seed exists, so the encoder has no copy or phrase.
  This is not the full 103011-byte archive payload. )
bytes-param: verifier-fragment 16 ;

: literal16-program ( -- script )
    16 cell>byte 0 cell>byte bytes-cat 0 cell>byte bytes-cat
    verifier-fragment bytes-cat
    bsv-empty swap bsv-push
    op-dup op-3 op-split op-swap op-bin2num op-split op-0 op-equalverify ;
