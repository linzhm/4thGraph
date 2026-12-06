REQUIRE BSV

( FIPS 204 SampleInBall with the 221-byte bound from Appendix C.
  The generated Script replaces that SHAKE stream with a 256-byte
  polynomial. Negative coefficients use one-byte ScriptNum notation. )

: ml-dsa-sample-unsigned ( script -- script )
    bytes-hex 00 bsv-push op-cat op-bin2num ;

: ml-dsa-sample-start ( script cell -- script )
    ( Build cell: first selection index, 256 minus tau.
      Runtime stack on return: guard mask, byte multiplier, padding,
      signs, active polynomial prefix, unread draws. )
    swap op-size 221 bsv-num op-numequalverify op-toaltstack
    bytes-hex 80 bsv-push 256 bsv-tile-top
    bytes-hex 00 bsv-push op-cat
    op-1 256 bsv-tile-top
    bytes-hex ff bsv-push 256 bsv-tile-top
    op-fromaltstack op-8 op-split op-swap ml-dsa-sample-unsigned
    op-0 swap bsv-num op-num2bin op-rot ;

: ml-dsa-sample-first-match ( script cell -- script )
    ( Pad unread draws with ff. Guard bits prevent borrow across bytes,
      then isolate the accepted draw positions from the difference.
      Keep a zero sign byte in both vectors for the bitwise comparison. )
    swap op-dup op-4 op-pick op-cat 256 bsv-num op-split op-drop
    bytes-hex 00 bsv-push op-cat
    op-dup op-7 op-pick op-or op-bin2num
    swap 127 - bsv-num op-7 op-pick op-mul op-sub
    257 bsv-num op-num2bin
    op-and op-invert op-6 op-pick op-and

    ( The first hit and lower bytes become ff under x XOR its predecessor.
      The minimal positive encoding includes one zero sign byte, making
      its length two more than the first accepted byte's index. )
    op-dup op-bin2num op-dup op-verify op-1sub
    257 bsv-num op-num2bin op-xor op-bin2num op-size op-nip op-2 op-sub ;

: ml-dsa-sample-update ( script -- script )
    ( Consume all rejected draws and the accepted draw j. )
    op-split op-nip op-1 op-split op-swap ml-dsa-sample-unsigned

    ( Append the next sign at i, then move it to j. Rotate the intervening
      coefficients by one to copy the old j coefficient to i. When j = i,
      the rotation splits an empty string at zero. )
    op-swap op-toaltstack op-rot op-dup op-2 op-div op-toaltstack
    op-2 op-mod op-if op-1negate op-else op-1 op-endif
    op-rot op-swap op-cat op-swap op-split op-size op-1sub
    op-split op-swap op-size op-0notequal op-split op-swap op-cat
    op-cat op-cat op-fromaltstack op-swap op-fromaltstack ;

: ml-dsa-sample-stream ( script cell -- script )
    tuck ml-dsa-sample-start swap
    255 128 do
        dup i > 0= if
            swap i ml-dsa-sample-first-match ml-dsa-sample-update swap
        then
    loop
    ( The last index accepts every byte but still needs one unread draw. )
    drop op-0 ml-dsa-sample-update
    op-drop op-toaltstack op-2drop op-2drop op-fromaltstack ;

: ml-dsa-sample-stream-44 ( -- script )
    bsv-empty 217 ml-dsa-sample-stream ;

: ml-dsa-sample-stream-65 ( -- script )
    bsv-empty 207 ml-dsa-sample-stream ;

: ml-dsa-sample-stream-87 ( -- script )
    bsv-empty 196 ml-dsa-sample-stream ;
