REQUIRE token-proof-values.fth
REQUIRE stdlib/wallet/pels-successor.fth

bytes-param: holder-key 33 ;
bytes-param: binding-key 33 ;

: continuing-proof-companion ( -- script )
    ( Runtime: funding signer signature, verifier ForkID ALL preimage, proof with auxiliaries. )
    bsv-empty op-depth op-3 op-numequalverify op-swap
    op-size 227 bsv-num op-numequalverify
    op-dup op-size 52 bsv-num op-sub op-split op-nip pels-assert-all op-drop
    op-hash256 op-rot
    op-dup op-size op-1sub op-split op-nip bytes-hex 41 bsv-push op-equalverify op-toaltstack
    op-dup pels-binding-der bytes-hex 41 bsv-push op-cat op-toaltstack
    same-spend-public-packet bsv-groth16-verify op-verify
    op-fromaltstack op-fromaltstack op-codeseparator
    holder-key bsv-push op-checksigverify binding-key bsv-push op-checksig
;
