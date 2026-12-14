REQUIRE stdlib/script-fragments.fth
REQUIRE stdlib/wallet/pels-successor.fth

( Fixed SHA-256 profile for SP1 v5.2.4 native Compressed. )
bytes-param: sp1-namespace-program-vk 32 ;
bytes-param: sp1-namespace-recursion-root 32 ;
bytes-param: sp1-namespace-lease-amount 8 ;

: sp1-namespace-pv-field ( script cell cell -- script )
    { code offset width }
    code op-dup offset bsv-num op-split op-nip width bsv-num op-split op-drop
;

: sp1-namespace-bind-history ( script -- script )
    ( Runtime: statement recursion-public-values -- statement. )
    ( The caller derives the 100-byte statement for the actual consumed Lease. )
    ( The recursion verifier must authenticate these exact field bytes. )
    op-size 924 bsv-num op-numequalverify
    op-over op-size 100 bsv-num op-numequalverify op-sha256
    op-over 128 bsv-num op-split op-drop
    32 0 do
        op-4 op-split op-swap op-toaltstack
        op-swap op-1 op-split op-swap bytes-hex 000000 bsv-push op-cat
        op-fromaltstack op-equalverify op-swap
    loop
    op-2drop
    ( SDK order is sp1_vk_digest[190..198], vk_root[198..206], is_complete[220], exit_code[222]. )
    760 32 sp1-namespace-pv-field sp1-namespace-program-vk bsv-push op-equalverify
    792 32 sp1-namespace-pv-field sp1-namespace-recursion-root bsv-push op-equalverify
    880 4 sp1-namespace-pv-field bytes-hex 01000000 bsv-push op-equalverify
    888 4 sp1-namespace-pv-field bytes-hex 00000000 bsv-push op-equalverify
    op-drop
;

: sp1-namespace-native-statement ( script -- script )
    ( Runtime: context preimage state -- statement. )
    ( Context is the trusted #487 digest. The native Lease must authenticate )
    ( this same ALL preimage and obtain state from its actual locking Script. )
    op-size 129 bsv-num op-numequalverify
    op-2 op-pick op-size 32 bsv-num op-numequalverify op-drop
    op-swap
    op-dup 68 bsv-num op-split op-nip 36 bsv-num op-split op-drop op-toaltstack
    op-size 52 bsv-num op-sub op-split pels-assert-all
    op-8 op-split op-drop sp1-namespace-lease-amount bsv-push op-equalverify
    pels-read-script-code
    op-swap bytes-hex 4c81 bsv-push op-swap op-cat
    bytes-hex ab bsv-push op-cat op-swap op-cat
    op-size pels-script-size op-swap op-cat
    sp1-namespace-lease-amount bsv-push op-swap op-cat op-hash256
    op-fromaltstack op-swap op-cat op-cat
;
