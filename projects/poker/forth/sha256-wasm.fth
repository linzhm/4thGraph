\ SHA-256 for public proof bundles and transaction construction in the Forth WASM client.
create sha-constants
$428a2f98 , $71374491 , $b5c0fbcf , $e9b5dba5 , $3956c25b , $59f111f1 , $923f82a4 , $ab1c5ed5 ,
$d807aa98 , $12835b01 , $243185be , $550c7dc3 , $72be5d74 , $80deb1fe , $9bdc06a7 , $c19bf174 ,
$e49b69c1 , $efbe4786 , $0fc19dc6 , $240ca1cc , $2de92c6f , $4a7484aa , $5cb0a9dc , $76f988da ,
$983e5152 , $a831c66d , $b00327c8 , $bf597fc7 , $c6e00bf3 , $d5a79147 , $06ca6351 , $14292967 ,
$27b70a85 , $2e1b2138 , $4d2c6dfc , $53380d13 , $650a7354 , $766a0abb , $81c2c92e , $92722c85 ,
$a2bfe8a1 , $a81a664b , $c24b8b70 , $c76c51a3 , $d192e819 , $d6990624 , $f40e3585 , $106aa070 ,
$19a4c116 , $1e376c08 , $2748774c , $34b0bcb5 , $391c0cb3 , $4ed8aa4a , $5b9cca4f , $682e6ff3 ,
$748f82ee , $78a5636f , $84c87814 , $8cc70208 , $90befffa , $a4506ceb , $bef9a3f7 , $c67178f2 ,
create sha-initial
$6a09e667 , $bb67ae85 , $3c6ef372 , $a54ff53a , $510e527f , $9b05688c , $1f83d9ab , $5be0cd19 ,
create sha-state 64 allot
create sha-work 64 allot
create sha-schedule 512 allot
create sha-pad 128 allot

: sha-rotr ( value rotation -- word ) { value rotation -- }
    value rotation rshift value 32 rotation - lshift or $ffffffff and ;

: sha-small-s0 ( x -- word )
    dup 7 sha-rotr over 18 sha-rotr xor swap 3 rshift xor ;

: sha-small-s1 ( x -- word )
    dup 17 sha-rotr over 19 sha-rotr xor swap 10 rshift xor ;

: sha-big-s0 ( x -- word )
    dup 2 sha-rotr over 13 sha-rotr xor swap 22 sha-rotr xor ;

: sha-big-s1 ( x -- word )
    dup 6 sha-rotr over 11 sha-rotr xor swap 25 sha-rotr xor ;

: sha-read-be32 ( at -- word ) { at -- }
    0 4 0 do 8 lshift at i + c@ or loop ;

: sha-write-be ( word output count -- ) { word output count -- }
    count 0 do word count 1- i - 8 * rshift output i + c! loop ;

: sha-expand ( block -- ) { block -- }
    16 0 do block i 4 * + sha-read-be32 sha-schedule i cells + ! loop
    64 16 do
        sha-schedule i 2 - cells + @ sha-small-s1
        sha-schedule i 7 - cells + @ +
        sha-schedule i 15 - cells + @ sha-small-s0 +
        sha-schedule i 16 - cells + @ + $ffffffff and sha-schedule i cells + !
    loop ;

: sha-choice ( e f g -- word ) { e f g -- }
    e f and e invert g and xor ;

: sha-majority ( a b c -- word ) { a b c -- }
    a b and a c and xor b c and xor ;

: sha-t1 ( index -- word ) { index -- }
    sha-work 56 + @ sha-work 32 + @ sha-big-s1 +
    sha-work 32 + @ sha-work 40 + @ sha-work 48 + @ sha-choice +
    sha-constants index cells + @ + sha-schedule index cells + @ + ;

: sha-t2 ( -- word )
    sha-work @ sha-big-s0 sha-work @ sha-work 8 + @ sha-work 16 + @ sha-majority + ;

: sha-round ( t1 t2 -- ) { t1 t2 -- }
    sha-work sha-work 8 + 56 move
    sha-work 32 + @ t1 + $ffffffff and sha-work 32 + !
    t1 t2 + $ffffffff and sha-work ! ;

: sha-compress ( block -- )
    sha-expand
    sha-state sha-work 64 move
    64 0 do i sha-t1 sha-t2 sha-round loop
    8 0 do
        sha-work i cells + @ sha-state i cells + dup @ rot + $ffffffff and swap !
    loop ;

: sha-tail ( source length remainder -- ) { source length remainder -- }
    sha-pad 128 erase
    source length remainder - + sha-pad remainder move
    128 sha-pad remainder + c!
    length 8 * sha-pad remainder 56 < if 56 else 120 then + 8 sha-write-be
    sha-pad sha-compress
    remainder 56 >= if sha-pad 64 + sha-compress then ;

: poker-sha256 ( source length digest -- ) { source length digest -- }
    sha-initial sha-state 64 move
    length 64 / 0 ?do source i 64 * + sha-compress loop
    source length length 64 mod sha-tail
    8 0 do sha-state i cells + @ digest i 4 * + 4 sha-write-be loop ;
