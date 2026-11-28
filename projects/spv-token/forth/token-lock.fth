REQUIRE BSV
REQUIRE stdlib/secp256k1.fth

( Build the archived single-token lock. Arguments are owner, policy, and the
  exact eight-byte little-endian token quantity. All are public parameters. )

: token-reverse32 ( script -- script )
    bsv-empty op-1 op-split op-swap op-toaltstack 31 bsv-repeat-code bsv-cat-code
    bsv-empty op-fromaltstack op-cat 31 bsv-repeat-code bsv-cat-code ;

: token-binding-der ( script -- script )
    token-reverse32 bytes-hex 00 bsv-push op-cat op-bin2num
    secp256k1-gx op-add secp256k1-order op-mod op-dup op-verify
    op-dup secp256k1-order op-swap op-sub op-min op-size op-toaltstack
    32 bsv-num op-num2bin token-reverse32 32 bsv-num op-fromaltstack op-sub op-split op-nip
    op-size op-tuck op-toaltstack op-cat
    bytes-hex 022079be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f8179802 bsv-push
    op-swap op-cat op-fromaltstack 36 bsv-num op-add bytes-hex 30 bsv-push
    op-swap op-cat op-swap op-cat ;

: token-binding-key ( script -- script )
    bytes-hex 0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798 bsv-push ;

: token-verify-forkid ( script -- script )
    op-dup op-size op-4 op-sub op-split op-nip bytes-hex 41000000 bsv-push
    op-equalverify op-hash256 op-dup token-binding-der bytes-hex 41 bsv-push op-cat
    token-binding-key op-checksigverify ;

: token-verifier-hash ( script -- script )
    op-dup op-toaltstack token-verify-forkid
    op-drop op-fromaltstack op-4 op-split op-nip 32 bsv-num op-split op-drop
    op-over op-hash256 op-equalverify
    36 bsv-num op-split op-drop op-over op-hash256
    bytes-hex 00000000 bsv-push op-cat op-equalverify
    41 bsv-num op-split op-swap op-4 op-split op-nip op-1 op-split op-drop
    bytes-hex 01 bsv-push op-equalverify op-1 op-split op-swap
    bytes-hex 00 bsv-push op-cat op-bin2num op-dup op-0 253 bsv-num op-within op-verify
    op-split op-nip op-4 op-split op-nip op-1 op-split op-swap
    bytes-hex 01 bsv-push op-equalverify op-8 op-split op-nip
    op-size op-4 op-sub op-split op-drop op-sha256 ;

: token-lock ( bytes bytes bytes -- script )
    ( Build-time arguments, bottom to top: owner, policy, quantity. )
    bsv-empty bytes-hex 4253562f434354502f70726570617265642d62617463682f763100 bsv-push op-drop
    swap bsv-push op-drop op-depth op-4 op-numequalverify token-verifier-hash
    swap bsv-push op-equalverify swap bsv-push op-checksig ;
