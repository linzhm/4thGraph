REQUIRE stdlib/stark-sha256.fth
REQUIRE poseidon2.fth

: sp1-check-digest-limb ( script -- script )
    op-1 op-split op-swap bytes-hex 000000 bsv-push op-cat op-toaltstack
    op-swap op-4 op-split op-swap op-fromaltstack op-equalverify op-swap
;

( Input packet: 12 guest bytes, 176 shard fields, 8 main-commitment fields. )
( Output: unchanged field encodings, ready for transcript absorption. )
: sp1-core-statement-sized ( script bytes bytes cell -- script )
    { code expected-public vk-preamble packet-bytes }
    code packet-bytes stark-packet-entry op-dup 12 bsv-num op-split op-swap
    op-dup expected-public bsv-push op-equalverify op-sha256
    bsv-empty sp1-check-digest-limb 32 script-append-repeated op-drop
    32 bsv-num op-split op-swap op-0 32 bsv-num op-num2bin op-equalverify
    ( Start at the verifying key PC, halt successfully, and use shard and execution indices 1. )
    20 bsv-num op-split op-swap vk-preamble 32 4 bytes-slice
    bytes-hex 00000000000000000100000001000000 bytes-cat bsv-push op-equalverify
    ( Previous init and finalization addresses must both be zero for the sole shard. )
    128 bsv-num op-split op-swap op-0 128 bsv-num op-num2bin op-equalverify
    128 bsv-num op-split op-nip
    128 bsv-num op-split op-swap op-0 128 bsv-num op-num2bin op-equalverify op-drop
    12 bsv-num op-split op-nip
;

: sp1-core-statement ( script bytes bytes -- script ) 748 sp1-core-statement-sized ;

: sp1-decode-field ( script -- script )
    op-4 op-split op-swap script-le-unsigned
    op-dup sp1-babybear-prime bsv-num op-lessthan op-verify op-swap
;

( Replace the rate lanes with eight new fields. Retain the eight capacity lanes. )
: sp1-absorb-block-with-passes ( script cell -- script )
    { code passes }
    code bsv-empty sp1-decode-field 8 script-append-repeated op-toaltstack
    bsv-empty 16 bsv-num op-roll op-drop 8 script-append-repeated
    bsv-empty 15 bsv-num op-roll 8 script-append-repeated
    passes sp1-core-permute-with-passes op-fromaltstack
;

: sp1-absorb-block-with-modulus ( script cell -- script ) sp1-absorb-block-with-passes ;
: sp1-absorb-block ( script -- script ) 0 sp1-absorb-block-with-modulus ;

( Absorb the fixed VK, shard public fields, and main commitment. Keep the state and any tail. )
: sp1-core-prefix-state ( script bytes -- script )
    { code vk-preamble }
    code vk-preamble bsv-push op-swap op-cat op-toaltstack
    bsv-empty op-0 16 script-append-repeated op-fromaltstack
    bsv-empty sp1-absorb-block 26 script-append-repeated
;

( Output: the two degree-four local permutation challenges, first coefficient on top. )
: sp1-core-first-challenges ( script bytes -- script )
    sp1-core-prefix-state op-drop
    bsv-empty op-toaltstack 8 script-append-repeated
    4 script-drop-pairs 8 script-restore-items
;

( Local replay adapter. The compared challenge is an upstream test oracle. )
: sp1-core-prefix-check ( bytes bytes bytes -- script )
    { expected-public vk-preamble expected-challenges }
    bsv-empty expected-public vk-preamble sp1-core-statement vk-preamble sp1-core-first-challenges
    8 0 do
        expected-challenges i 4 * 4 bytes-slice bytes>u64-le bsv-num op-numequalverify
    loop op-1
;
