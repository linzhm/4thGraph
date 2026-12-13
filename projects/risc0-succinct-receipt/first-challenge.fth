REQUIRE ./transcript.fth

( Hash a fixed 16-byte protocol or circuit identifier, one field cell per byte. )
: append-context-digest ( script bytes script -- script )
    { code identifier permutation -- }
    code 16 0 do identifier i bytes-index bsv-num loop
    8 0 do op-0 loop
    permutation bsv-cat-code append-poseidon-digest ;

( Before squeezing: add a digest into the first eight cells, then permute. )
( Runtime stack: 24 RNG cells digest -- 24 RNG cells'. )
: append-transcript-absorb ( script script -- script )
    { code permutation -- }
    code bsv-empty append-read-field-word 8 script-append-repeated op-drop
    24 0 do
        8 i + script-pick-depth
        i 15 > if i 15 - script-pick-depth op-add append-babybear-reduce then
        op-toaltstack
    loop
    16 script-drop-pairs 24 script-restore-items permutation bsv-cat-code ;

: append-seeded-globals ( script script -- script )
    { code permutation -- }
    code permutation append-transcript-commitment op-toaltstack
    24 0 do op-0 loop
    ( RISC0_STARK:v1__ )
    bytes-hex 52495343305f535441524b3a76315f5f
    permutation append-context-digest permutation append-transcript-absorb
    ( RECURSION:rev1v1 )
    bytes-hex 524543555253494f4e3a726576317631
    permutation append-context-digest permutation append-transcript-absorb
    op-fromaltstack permutation append-transcript-absorb ;

( Hash the next sibling pair in a packed row. Leave its remaining bytes on top. )
: append-next-merkle-parent ( script script -- script )
    { code permutation -- }
    code 64 bsv-num op-split op-toaltstack
    append-rate-words op-fromaltstack op-drop
    8 0 do op-0 loop
    permutation bsv-cat-code append-poseidon-digest
    op-fromaltstack ;

( The receipt contains 32 ordered top-layer digests for each trace group. )
: append-trace-root ( script script -- script )
    { code permutation -- }
    code
    5 0 do
        bsv-empty permutation append-next-merkle-parent 16 i rshift script-append-repeated
        op-drop
        bsv-empty op-cat 16 i rshift 1 - script-append-repeated
    loop ;

( The first read_rng element is cell 0, returned as an ordinary little-endian u32. )
: append-first-rng-cell ( script -- script )
    11 script-drop-pairs op-drop 4 bsv-num op-num2bin ;

( Checkpoint probe using a separate transcript from the official first challenge. )
( Runtime stack: raw-132-byte-prefix -- globals-lane-u32. )
: transcript-globals-lane ( -- script )
    bsv-empty eager-sbox poseidon2-permutation append-seeded-globals append-first-rng-cell ;

( Return the seeded state after code and data. The optional code check consumes only its own inputs. )
: append-code-data-state ( script script script -- script )
    { code permutation check-code -- }
    code op-size 2180 bsv-num op-numequalverify
    132 bsv-num op-split
    1024 bsv-num op-split op-toaltstack op-toaltstack
    ( The 32-digest top-row layout requires a domain with at least 64 leaves. )
    op-dup 128 bsv-num op-split op-nip script-le-unsigned
    4 bsv-num op-greaterthanorequal op-verify
    permutation append-seeded-globals
    op-fromaltstack permutation append-trace-root check-code bsv-cat-code permutation append-transcript-absorb
    op-fromaltstack permutation append-trace-root permutation append-transcript-absorb ;

( Runtime stack: raw-seal-through-data-top-row -- first-challenge-u32. )
: append-first-transcript-challenge ( script script -- script )
    bsv-empty append-code-data-state append-first-rng-cell ;

: first-transcript-challenge ( -- script )
    bsv-empty eager-sbox poseidon2-permutation append-first-transcript-challenge ;

: first-transcript-challenge-deferred ( -- script )
    bsv-empty deferred-sbox poseidon2-permutation append-first-transcript-challenge ;

: first-transcript-challenge-cached-modulus ( -- script )
    bsv-empty cached-modulus-permutation append-first-transcript-challenge ;

( Runtime stack: expected-challenge raw-seal-through-data-top-row -- true. )
: check-first-transcript-challenge ( -- script )
    first-transcript-challenge op-equal ;

: check-first-transcript-challenge-deferred ( -- script )
    first-transcript-challenge-deferred op-equal ;

: check-first-transcript-challenge-cached-modulus ( -- script )
    first-transcript-challenge-cached-modulus op-equal ;
