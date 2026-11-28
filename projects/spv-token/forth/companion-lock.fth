REQUIRE token-lock.fth

( Archived insert layout: 58 phrases, 1304 phrase insertions, 239 copies.
  The parameters below commit to the verifier field and the encoded data.
  Other layouts require their own verified framing and decoder parameters. )

: companion-slice ( script cell cell -- script )
    rot rot bsv-num op-split op-nip swap bsv-num op-split op-drop ;

: companion-decoder-start ( script -- script )
    op-dup op-3 op-split op-swap op-bin2num op-split
    op-3 op-split op-swap op-bin2num op-split op-toaltstack ;
: companion-read-phrase ( script -- script )
    op-2 op-split op-swap op-bin2num op-split ;
: companion-phrase-middle ( script -- script )
    op-0 op-equalverify 58 bsv-num op-roll op-fromaltstack
    op-3 op-split op-swap op-bin2num op-split op-toaltstack ;
: companion-insert-phrase ( script -- script )
    op-5 op-split op-toaltstack op-3 op-split op-bin2num op-pick
    op-swap op-bin2num op-rot op-swap op-split op-rot op-swap op-cat op-cat op-fromaltstack ;
: companion-insert-copy ( script -- script )
    op-8 op-split op-toaltstack op-3 op-split op-swap op-bin2num
    op-rot op-swap op-split op-toaltstack op-swap op-3 op-split op-bin2num
    op-swap op-bin2num op-2 op-pick op-swap op-split op-nip op-swap op-split op-drop
    op-cat op-fromaltstack op-cat op-fromaltstack ;
: companion-quote-double ( script -- script ) op-dup op-cat ;
: companion-quote-add ( script -- script ) op-over op-cat ;
: companion-quote-58 ( script -- script )
    bsv-empty companion-read-phrase script>bytes bsv-push op-dup
    companion-quote-double companion-quote-add companion-quote-double companion-quote-add
    companion-quote-double companion-quote-double companion-quote-add companion-quote-double op-nip ;
: companion-quote-1304 ( script -- script )
    bsv-empty companion-insert-phrase script>bytes bsv-push op-dup
    companion-quote-double companion-quote-double companion-quote-add
    companion-quote-double companion-quote-double companion-quote-double
    companion-quote-double companion-quote-add companion-quote-double companion-quote-add
    companion-quote-double companion-quote-double companion-quote-double op-nip ;
: companion-quote-29 ( script -- script )
    bsv-empty op-2drop script>bytes bsv-push op-dup
    companion-quote-double companion-quote-add companion-quote-double companion-quote-add
    companion-quote-double companion-quote-double companion-quote-add op-nip ;
: companion-quote-239 ( script -- script )
    bsv-empty companion-insert-copy script>bytes bsv-push op-dup
    companion-quote-double companion-quote-add companion-quote-double companion-quote-add
    companion-quote-double companion-quote-double companion-quote-add companion-quote-double companion-quote-add
    companion-quote-double companion-quote-add companion-quote-double companion-quote-add op-nip ;
: companion-quote-decoder ( script -- script )
    bsv-empty companion-decoder-start script>bytes bsv-push
    companion-quote-58 op-cat
    bsv-empty companion-phrase-middle script>bytes bsv-push op-cat
    companion-quote-1304 op-cat
    bsv-empty op-0 op-equalverify op-toaltstack script>bytes bsv-push op-cat
    companion-quote-29 op-cat
    bsv-empty op-fromaltstack op-fromaltstack script>bytes bsv-push op-cat
    companion-quote-239 op-cat
    bsv-empty op-0 op-equalverify script>bytes bsv-push op-cat ;

: companion-context ( script -- script )
    op-dup op-size 192 bsv-num op-numequalverify
    op-dup op-size op-4 op-sub op-split op-nip bytes-hex 43000000 bsv-push
    op-equalverify op-hash256 op-toaltstack
    op-over op-size 108 bsv-num op-numequalverify op-hash256 op-over
    4 32 companion-slice op-equalverify op-over 0 36 companion-slice
    op-over 68 36 companion-slice op-equalverify 152 32 companion-slice op-toaltstack ;

: companion-bind-verifier ( script bytes -- script )
    swap op-4 op-pick op-sha256 swap bsv-push op-equalverify
    op-3 op-pick op-size 127 bsv-num op-numequalverify
    op-dup 4 1 companion-slice bytes-hex 01 bsv-push op-equalverify
    op-dup 41 1 companion-slice bytes-hex 48 bsv-push op-equalverify
    op-dup 118 1 companion-slice bytes-hex 01 bsv-push op-equalverify
    op-5 op-pick op-cat op-3 op-pick op-size op-4 op-numequalverify
    op-cat op-hash256 bytes-hex 00000000 bsv-push op-cat
    op-1 op-pick 36 36 companion-slice op-equalverify
    36 72 companion-slice op-toaltstack op-swap op-drop op-swap op-drop op-swap op-drop ;

: companion-open-parent ( script bytes -- script )
    swap op-over op-sha256 swap bsv-push op-equalverify
    op-size 37 bsv-num op-numequalverify op-dup 0 1 companion-slice
    bytes-hex 01 bsv-push op-equal op-if 1 36 companion-slice op-dup op-toaltstack
    bytes-hex 0200000003 bsv-push op-swap op-cat
    ( CompactSize for the archived program and its encoded data push. )
    bytes-hex fe6f0702004e63920100 bsv-push op-cat op-swap op-cat
    companion-quote-decoder op-cat bytes-hex 20 bsv-push op-cat op-sha256
    bytes-hex 01 bsv-push op-swap op-cat bytes-hex c0050200 bsv-push op-cat
    op-fromaltstack op-cat op-else
    bytes-hex 00000000000000000000000000000000000000000000000000000000000000000000000000 bsv-push
    op-equalverify op-drop
    bytes-hex 00000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000 bsv-push
    op-endif ;

: companion-receipt ( script -- script )
    op-cat bytes-hex 4253562f5350562d746f6b656e2f7368617265642d74656d706c6174652f763100 bsv-push
    op-swap op-cat op-hash256
    bytes-hex 000000000000000045006a214253562f5350562d746f6b656e2f7368617265642d74656d706c6174652f76310020 bsv-push
    op-swap op-cat ;

: companion-lock ( bytes bytes -- script )
    ( Build-time stack: verifier-field SHA256, encoded-data SHA256. )
    bsv-empty
    bytes-hex 0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000 bsv-push op-drop
    companion-context rot companion-bind-verifier swap companion-open-parent
    op-fromaltstack op-swap companion-receipt op-hash256 op-fromaltstack op-equalverify op-fromaltstack
    token-binding-der bytes-hex 43 bsv-push op-cat op-codeseparator token-binding-key op-checksig ;
