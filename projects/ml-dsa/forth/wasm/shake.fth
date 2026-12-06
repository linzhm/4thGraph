( FIPS 202 SHAKE128 and SHAKE256 share Keccak-f[1600] and differ in rate. )

create shake-state 200 allot
create shake-columns 40 allot
create shake-permuted 200 allot
create shake-rate 8 allot
create shake-position 8 allot

( Rho offsets indexed by five times x plus y. )
create shake-rotations
  0 , 36 , 3 , 41 , 18 ,
  1 , 44 , 10 , 45 , 2 ,
  62 , 6 , 43 , 15 , 61 ,
  28 , 55 , 25 , 21 , 56 ,
  27 , 20 , 39 , 8 , 14 ,

create shake-rounds
  $0000000000000001 , $0000000000008082 , $800000000000808a ,
  $8000000080008000 , $000000000000808b , $0000000080000001 ,
  $8000000080008081 , $8000000000008009 , $000000000000008a ,
  $0000000000000088 , $0000000080008009 , $000000008000000a ,
  $000000008000808b , $800000000000008b , $8000000000008089 ,
  $8000000000008003 , $8000000000008002 , $8000000000000080 ,
  $000000000000800a , $800000008000000a , $8000000080008081 ,
  $8000000000008080 , $0000000080000001 , $8000000080008008 ,

: shake-lane-offset ( x y -- offset )
  5 * + cells ;

: shake-rotate-left ( lane count -- rotated ) { lane count -- }
  count 0= if
    lane
  else
    lane count lshift lane 64 count - rshift or
  then ;

: shake-parity ( x -- ) { x -- }
  0
  5 0 do
    x i shake-lane-offset shake-state + @ xor
  loop
  x cells shake-columns + ! ;

: shake-adjust ( x delta -- ) { x delta -- }
  5 0 do
    x i shake-lane-offset shake-state + dup @ delta xor swap !
  loop ;

: shake-theta ( -- )
  5 0 do i shake-parity loop
  5 0 do
    i i 4 + 5 mod cells shake-columns + @
    i 1+ 5 mod cells shake-columns + @ 1 shake-rotate-left xor shake-adjust
  loop ;

: shake-move-lane ( x y -- ) { x y -- }
  x y shake-lane-offset shake-state + @
  x 5 * y + cells shake-rotations + @ shake-rotate-left
  y x 2 * y 3 * + 5 mod shake-lane-offset shake-permuted + ! ;

: shake-rho-pi ( -- )
  5 0 do
    5 0 do i j shake-move-lane loop
  loop ;

: shake-chi-lane ( x y -- ) { x y -- }
  x 1+ 5 mod y shake-lane-offset shake-permuted + @ invert
  x 2 + 5 mod y shake-lane-offset shake-permuted + @ and
  x y shake-lane-offset shake-permuted + @ xor
  x y shake-lane-offset shake-state + ! ;

: shake-chi ( -- )
  5 0 do
    5 0 do i j shake-chi-lane loop
  loop ;

: shake-permute ( -- )
  24 0 do
    shake-theta shake-rho-pi shake-chi
    shake-state @ i cells shake-rounds + @ xor shake-state !
  loop ;

: shake-xor-byte ( value offset -- )
  shake-state + dup c@ rot xor swap c! ;

: shake-advance ( -- )
  shake-position @ 1+ dup shake-rate @ = if
    drop shake-permute 0
  then
  shake-position ! ;

( The caller selects 168 bytes for SHAKE128 or 136 for SHAKE256. )
: shake-begin ( rate -- )
  shake-rate ! shake-state 200 erase
  0 shake-position ! ;

: shake-absorb ( addr len -- ) { addr len -- }
  len 0 ?do
    addr i + c@ shake-position @ shake-xor-byte
    shake-advance
  loop ;

: shake-finish ( -- )
  31 shake-position @ shake-xor-byte
  128 shake-rate @ 1- shake-xor-byte
  shake-permute
  0 shake-position ! ;

: shake-squeeze ( addr len -- ) { addr len -- }
  len 0 ?do
    shake-state shake-position @ + c@ addr i + c!
    shake-advance
  loop ;
