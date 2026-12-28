REQUIRE direct-fixed-experiment/direct_fixed_delivery.fth

( Free only. A 52-byte holder and Zone replaces the paid 104-byte payload. )
: free-five ( script -- script )
    op-2 op-pick op-size 52 bsv-num op-numequal op-nip
    op-if
        op-swap op-toaltstack weighted-context weighted-open-inputs
        bytes-hex 03 bsv-push exit-domain bsv-push 68 36 preimage-field op-cat op-sha256 op-cat
        op-2 op-pick op-cat direct-prepaid-term bsv-push op-cat
        bytes-hex 0000000000000000 bsv-push op-cat
        exit-free-state bsv-push lifecycle-reserve-output op-hash256 op-cat
        direct-split-lease-code bsv-push split-serialize-lease
        op-hash256 12 32 trailer-field op-equalverify
        op-2drop op-drop op-fromaltstack op-hash256 pels-bind-digest op-drop op-1
    op-else direct-fixed-delivery op-endif
;
