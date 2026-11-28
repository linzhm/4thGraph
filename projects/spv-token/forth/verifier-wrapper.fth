REQUIRE companion-lock.fth

( One-token archived verifier wrapper. The issuance root is a 32-byte wire txid.
  The script fragments below construct the exact transaction relation, not a
  pre-serialized verifier or proof. The pairing engine is a separate backend. )

: verifier-current-prevouts ( script -- script )
    op-dup op-size 192 bsv-num op-numequalverify
    op-dup op-size op-4 op-sub op-split op-nip bytes-hex 41000000 bsv-push
    op-equalverify op-hash256 op-dup op-toaltstack op-drop
    op-over op-size 108 bsv-num op-numequalverify op-hash256 op-over
    4 32 companion-slice op-equalverify ;

: verifier-parent-funding ( script -- script )
    op-5 op-pick op-size 1454 bsv-num op-numequalverify
    op-5 op-pick 0 1 companion-slice bytes-hex 01 bsv-push op-equal op-if
    op-dup op-hash256 op-6 op-pick 37 32 companion-slice op-equalverify
    op-dup 4 1 companion-slice bytes-hex 01 bsv-push op-equalverify
    op-dup 41 1 companion-slice bytes-hex 48 bsv-push op-equalverify
    op-dup 118 1 companion-slice bytes-hex 01 bsv-push op-equalverify
    op-dup 127 3 companion-slice bytes-hex fd2805 bsv-push op-equalverify
    127 1323 companion-slice op-sha256 op-2 op-pick op-equalverify
    op-else op-sha256
    ( SHA256 of the 1454-byte all-zero inactive parent-funding witness. )
    bytes-hex d2bae211c97817398d5bc9d38ae91bf3391db2ccae42fd80bb6af6a97a5c9341 bsv-push
    op-equalverify op-endif ;

: verifier-positive ( script -- script )
    bytes-hex 00 bsv-push op-cat op-bin2num op-dup op-0 op-greaterthan op-verify ;

: verifier-token-output ( script -- script )
    op-toaltstack op-dup 8 1 companion-slice
    bytes-hex 00 bsv-push op-cat op-bin2num op-2 op-4 op-within op-verify
    op-8 op-split op-swap
    ( 1000 satoshis, CompactSize 785, then the domain-prefixed token lock. )
    bytes-hex e803000000000000fd1103
    bsv-empty bytes-hex 4253562f434354502f70726570617265642d62617463682f763100 bsv-push op-drop
    script>bytes bytes-cat bytes-hex 08 bytes-cat bsv-push
    op-swap op-cat
    ( Reuse the exact holder-lock policy fragment, then insert D and owner. )
    bsv-empty op-drop op-depth op-4 op-numequalverify token-verifier-hash
    script>bytes bytes-hex 20 bytes-cat bsv-push op-cat op-fromaltstack op-cat
    bytes-hex 8821 bsv-push op-cat op-swap op-cat
    bsv-empty op-checksig script>bytes bsv-push op-cat ;

: verifier-reverse16 ( script -- script )
    bsv-empty op-1 op-split op-swap op-toaltstack 15 bsv-repeat-code bsv-cat-code
    bsv-empty op-fromaltstack op-cat 15 bsv-repeat-code bsv-cat-code ;

: verifier-prefix ( bytes -- script )
    bsv-empty verifier-current-prevouts
    op-over 36 36 companion-slice op-over 68 36 companion-slice op-equalverify
    152 32 companion-slice op-toaltstack 36 72 companion-slice verifier-parent-funding
    op-dup op-5 op-pick op-size 73 bsv-num op-numequalverify companion-receipt op-toaltstack
    36 36 companion-slice op-2 op-pick op-size op-8 op-numequalverify op-cat
    op-4 op-pick op-cat op-over op-size 32 bsv-num op-numequalverify op-swap op-cat
    bytes-hex 4253562f5350562d746f6b656e2f636c6f7365642d73696e676c652f763100
    rot bytes-cat bsv-push op-swap op-cat op-hash256 op-toaltstack
    op-1 op-pick verifier-positive op-3 op-pick op-size 41 bsv-num op-numequalverify
    0 8 companion-slice verifier-positive op-numequalverify
    op-2 op-pick op-over verifier-token-output
    op-fromaltstack op-swap op-fromaltstack op-swap op-cat op-hash256
    op-fromaltstack op-equalverify op-toaltstack op-2drop op-2drop op-drop op-fromaltstack
    op-16 op-split op-swap verifier-reverse16 op-swap verifier-reverse16 op-cat ;

: verifier-suffix ( -- script )
    bsv-empty op-verify op-fromaltstack token-binding-der bytes-hex 41 bsv-push op-cat
    op-codeseparator token-binding-key op-checksig ;
