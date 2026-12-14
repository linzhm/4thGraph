( Diagnostic adapter for one archived bincode BatchStarkProof. No spend entry. )
: rc2-slice ( script cell cell -- script )
    rot rot bsv-num op-split op-nip swap bsv-num op-split op-drop
;

( Canonical Goldilocks u64, append a sign byte before Script number decoding. )
: rc2-prime ( script -- script )
    bytes-hex 01000000ffffffff00 bsv-push
;
: rc2-gold ( script -- script )
    bytes-hex 00 bsv-push op-cat op-bin2num
    op-dup rc2-prime op-lessthan op-verify
;

( One binary Merkle cap root of four words. Only validate encoding here. )
: rc2-cap ( script -- script )
    op-8 op-split op-swap bytes-hex 0100000000000000 bsv-push op-equalverify
    4 0 do op-8 op-split op-swap rc2-gold op-drop loop
;
: rc2-header ( script -- script )
    op-dup 130 bsv-num op-split op-drop
    rc2-cap
    op-1 op-split op-swap bytes-hex 01 bsv-push op-equalverify
    rc2-cap rc2-cap
    bytes-hex 000700000000000000 bsv-push op-equalverify
;

( Seven present D2 lookup terminals. Both coordinates must sum to zero.
  Their binding to the permutation openings remains outstanding. )
: rc2-terminal-add ( script -- script )
    op-8 op-split op-swap rc2-gold op-rot op-add op-swap
;
: rc2-zero-sum ( script -- script )
    op-drop rc2-prime op-mod op-0 op-numequalverify
;
: rc2-lookups ( script -- script )
    op-dup 1151790 208 rc2-slice
    op-8 op-split op-swap bytes-hex 0700000000000000 bsv-push op-equalverify
    119 bsv-num op-split
    bytes-hex 07000000000000000a000000000000000800000000000000140000000000000013000000000000000f00000000000000110000000000000003000000000000000100000000000000000000000000000000 bsv-push op-equalverify
    op-dup op-0 op-swap
    7 0 do
        op-1 op-split op-swap bytes-hex 01 bsv-push op-equalverify
        rc2-terminal-add op-8 op-split op-nip
    loop rc2-zero-sum
    op-0 op-swap
    7 0 do op-9 op-split op-nip rc2-terminal-add loop rc2-zero-sum
;

( Each Statement value is a single byte encoded in a Goldilocks u64 LE. )
: rc2-byte ( script -- script )
    op-8 op-split op-swap op-1 op-split
    bytes-hex 00000000000000 bsv-push op-equalverify
    op-rot op-swap op-cat op-swap
;

( ... image serialized-successor proof -> ... image serialized-successor statement )
: rc2-decode ( script -- script )
    op-size 1154161 bsv-num op-numequalverify
    rc2-header rc2-lookups
    op-dup op-sha256 op-toaltstack
    1152308 bsv-num op-split op-nip
    33 bsv-num op-split op-swap
    bytes-hex 73746174656d656e7401000000000000000100000000000000bf00000000000000 bsv-push op-equalverify
    1528 bsv-num op-split op-drop op-0 op-swap
    191 0 do rc2-byte loop op-drop
;

( Compare the exact same image consumed by the v11 Lease suffix. )
: rc2-fields ( script -- script )
    op-dup 0 44 rc2-slice
    bytes-hex 594e534c494e3031338bdced44535575c8bb4a9e7372280a2046f7ee14dd1fe4cfd63dd0b2bf11b600000000 bsv-push op-equalverify
    op-dup 44 32 rc2-slice op-2 op-pick 144 32 rc2-slice op-equalverify
    op-dup 76 1 rc2-slice bytes-hex 06 bsv-push op-equalverify
    op-dup 77 6 rc2-slice op-2 op-pick 176 6 rc2-slice op-equalverify
    op-dup 83 32 rc2-slice op-2 op-pick 14 32 rc2-slice op-equalverify
    op-dup 115 36 rc2-slice op-3 op-pick 68 36 rc2-slice op-equalverify
    op-dup 151 32 rc2-slice op-2 op-pick op-sha256 op-equalverify
    op-dup 183 4 rc2-slice bytes-hex 14cd0000 bsv-push op-equalverify
    187 4 rc2-slice op-over 98 4 rc2-slice op-equalverify
    op-size 15232 bsv-num op-numequalverify
    op-dup 46 20 rc2-slice bytes-hex c8000000000000001976a914 bsv-push op-swap op-cat
    bytes-hex 88ac bsv-push op-cat op-cat op-hash256
    op-over 15208 32 rc2-slice op-equalverify
    op-size 15248 bsv-num op-numequalverify
;

( Test-only file integrity after semantic checks. Never a proof verdict. )
: rc2-sample ( script -- script )
    op-fromaltstack
    bytes-hex 97889b0667bf03cdcfb85787d1617b7e16b79891d3ed29e500a01de53da5a6e9 bsv-push op-equalverify
;

( Fail closed until the actual batch verifier is installed. )
: rc2-claim ( script -- script )
    rc2-decode rc2-fields rc2-sample op-0 op-verify
;
